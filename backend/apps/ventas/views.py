from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from django_filters.rest_framework import DjangoFilterBackend
from django.db.models import Count, Q, Prefetch
from django.db import DataError, transaction
from django.utils import timezone
from datetime import datetime, time
import logging

from apps.facturacion.exceptions import FacturaDuplicadaError, FacturaPersistenciaError
from apps.facturacion.models import FacturaElectronica
from apps.facturacion.serializers import FacturaElectronicaSerializer
from apps.facturacion.use_cases import emit_invoice_use_case
from apps.facturacion.services import (
    FactusAPIError,
    FactusApiVersionUnavailableError,
    FactusAuthError,
    FactusValidationError,
)
from apps.ventas.services import (
    anular_venta,
    build_cuentas_del_dia_summary,
    build_factura_ready_payload,
    build_pos_ticket_payload,
    cerrar_venta_local,
    enviar_venta_a_caja,
    estado_electronico_ui,
    get_cuentas_del_dia_queryset,
    registrar_salida_inventario,
)
from apps.ventas.permissions import has_caja_access, is_admin_user

from .models import Cliente, Venta, DetalleVenta, SolicitudDescuento
from .serializers import (
    ClienteSerializer,
    VentaListSerializer,
    VentaDetailSerializer,
    VentaCreateSerializer,
    SolicitudDescuentoSerializer,
)

logger = logging.getLogger(__name__)


def _is_admin(user):
    return is_admin_user(user)


def _is_caja(user):
    return has_caja_access(user)


_registrar_salida_inventario = registrar_salida_inventario


def _to_bool(value, default=True):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {'true', '1', 'si', 'sí', 'yes', 'y', 'on'}:
            return True
        if normalized in {'false', '0', 'no', 'n', 'off', ''}:
            return False
    return default


def _factus_error_category(exc: Exception) -> tuple[str, str]:
    message = str(exc)
    provider_detail = str(getattr(exc, 'provider_detail', '') or '')
    detail = f'{message} {provider_detail}'.lower()
    if (
        'cliente seleccionado no tiene número de identificación' in detail
        or 'cliente seleccionado no tiene tipo de documento configurado' in detail
        or 'cliente seleccionado no tiene tipo de documento homologado' in detail
        or 'no está homologado para factus' in detail
        or 'cliente general no puede usarse para facturación electrónica' in detail
        or 'fak21' in detail
    ):
        return (
            'FACTURA_LOCAL_OK_DATOS_CLIENTE_INVALIDOS',
            'Validación local/proveedor: datos del cliente incompletos para facturación electrónica.',
        )
    if (
        'factura pendiente por enviar a la dian' in detail
        or 'factus_pending_dian_409' in detail
    ):
        return (
            'FACTURA_LOCAL_OK_PENDIENTE_DIAN',
            'La factura quedó pendiente de procesamiento en Factus/DIAN.',
        )
    return (
        'FACTURA_LOCAL_OK_EMISION_ELECTRONICA_FALLIDA',
        'Error al enviar la factura electrónica a Factus.',
    )


def _factus_http_status_and_code(exc: Exception) -> tuple[int, str]:
    detail = f'{str(exc)} {str(getattr(exc, "provider_detail", "") or "")}'.lower()
    if isinstance(exc, (DataError, FacturaPersistenciaError)):
        return status.HTTP_200_OK, 'ERROR_PERSISTENCIA'
    if isinstance(exc, FacturaDuplicadaError):
        return status.HTTP_409_CONFLICT, 'DUPLICATE_REFERENCE_CODE'
    if isinstance(exc, FactusApiVersionUnavailableError):
        return status.HTTP_502_BAD_GATEWAY, 'FACTUS_API_VERSION_UNAVAILABLE'
    if 'se bloquea la asociación' in detail or 'devolvió number=' in detail or 'devolvió reference_code=' in detail:
        return status.HTTP_409_CONFLICT, 'MISMATCH_DOCUMENTAL'
    if isinstance(exc, FactusValidationError):
        return status.HTTP_422_UNPROCESSABLE_ENTITY, 'ERROR_VALIDACION_LOCAL'
    if isinstance(exc, FactusAPIError) and int(getattr(exc, 'status_code', 0) or 0) == 422:
        provider_payload = getattr(exc, 'provider_payload', {}) or {}
        provider_errors = (((provider_payload.get('data') or {}).get('errors') or {}) if isinstance(provider_payload, dict) else {})
        if 'numbering_range_id' in provider_errors:
            return status.HTTP_422_UNPROCESSABLE_ENTITY, 'ERROR_RANGO_INVALIDO'
    if isinstance(exc, FactusAuthError):
        return status.HTTP_502_BAD_GATEWAY, 'FACTUS_AUTH_ERROR'
    return status.HTTP_502_BAD_GATEWAY, 'FACTUS_API_ERROR'


def _electronic_outcome(estado_electronico: str | None) -> str:
    normalized = str(estado_electronico or '').strip().upper()
    if normalized in {'ACEPTADA', 'ACEPTADA_CON_OBSERVACIONES'}:
        return 'EMITIDA_OK'
    if normalized in {'EN_PROCESO', 'PENDIENTE', 'PENDIENTE_DIAN', 'PENDIENTE_REINTENTO'}:
        return 'PENDIENTE'
    if normalized in {'RECHAZADA', 'ERROR_PERSISTENCIA', 'ERROR_INTEGRACION'}:
        return 'FALLIDA'
    return 'DESCONOCIDO'



class ClienteViewSet(viewsets.ModelViewSet):
    """ViewSet para gestionar clientes"""
    queryset = Cliente.objects.all()
    serializer_class = ClienteSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['tipo_documento', 'ciudad', 'is_active']
    search_fields = ['numero_documento', 'nombre', 'telefono', 'email']
    ordering_fields = ['nombre', 'created_at']
    ordering = ['nombre']
    
    @action(detail=False, methods=['get'])
    def buscar_por_documento(self, request):
        """
        Busca cliente por número de documento.
        
        GET /api/clientes/buscar_por_documento/?documento=222222
        """
        documento = request.query_params.get('documento', None)
        if not documento:
            return Response(
                {'error': 'Debe proporcionar el parámetro documento'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            cliente = Cliente.objects.get(numero_documento=documento, is_active=True)
            serializer = self.get_serializer(cliente)
            return Response(serializer.data)
        except Cliente.DoesNotExist:
            return Response(
                {'error': 'Cliente no encontrado'},
                status=status.HTTP_404_NOT_FOUND
            )


class VentaViewSet(viewsets.ModelViewSet):
    """ViewSet para gestionar ventas"""
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['tipo_comprobante', 'estado', 'vendedor', 'cliente']
    search_fields = ['numero_comprobante', 'cliente__nombre', 'cliente__numero_documento']
    ordering_fields = ['fecha', 'total']
    ordering = ['-fecha']

    @staticmethod
    def _get_fecha_range(fecha_inicio, fecha_fin):
        tz = timezone.get_current_timezone()
        inicio_dt = fin_dt = None
        if fecha_inicio:
            inicio_date = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
            inicio_dt = timezone.make_aware(
                datetime.combine(inicio_date, time.min),
                tz
            )
        if fecha_fin:
            fin_date = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
            fin_dt = timezone.make_aware(
                datetime.combine(fin_date, time.max),
                tz
            )
        return inicio_dt, fin_dt

    def _base_queryset(self):
        detalles_queryset = DetalleVenta.objects.select_related(
            # Evita N+1 al serializar cada detalle de venta.
            'producto',
            # Pre-carga relaciones frecuentes del producto en reportes/listados.
            'producto__categoria',
            'producto__proveedor',
        )
        queryset = Venta.objects.select_related(
            'cliente', 'vendedor', 'factura_electronica_factus'
        ).prefetch_related(
            Prefetch('detalles', queryset=detalles_queryset)
        ).all()
        return queryset

    def _cuentas_del_dia_queryset(self, fecha_inicio, fecha_fin):
        return get_cuentas_del_dia_queryset(
            fecha_inicio,
            fecha_fin,
            base_queryset=self._base_queryset(),
        )

    def get_queryset(self):
        queryset = self._base_queryset()
        fecha_inicio = self.request.query_params.get('fecha_inicio')
        fecha_fin = self.request.query_params.get('fecha_fin')
        estado = self.request.query_params.get('estado')
        inicio_dt, fin_dt = self._get_fecha_range(fecha_inicio, fecha_fin)
        date_field = 'facturada_at' if estado in {'FACTURADA', 'COBRADA'} else 'fecha'
        if inicio_dt:
            queryset = queryset.filter(**{f'{date_field}__gte': inicio_dt})
        if fin_dt:
            queryset = queryset.filter(**{f'{date_field}__lte': fin_dt})
        return queryset
    
    def get_serializer_class(self):
        """Retorna el serializer apropiado según la acción"""
        if self.action == 'list':
            return VentaListSerializer
        elif self.action in {'create', 'update', 'partial_update'}:
            return VentaCreateSerializer
        return VentaDetailSerializer

    def _emitir_factura_electronica(self, venta_id, user):
        try:
            logger.info('ventas.facturar.enviando_factus venta_id=%s', venta_id)
            use_case_result = emit_invoice_use_case(
                venta_id=venta_id,
                triggered_by=user,
                enforce_caja_rules=False,
            )
            venta = use_case_result.venta
            factura = use_case_result.factura
            warnings = use_case_result.warnings
            logger.info(
                'ventas.facturar.factus_ok venta_id=%s factura_number=%s estado_electronico=%s',
                venta.id,
                factura.number,
                factura.estado_electronico,
            )
        except (FactusValidationError, FactusAuthError, FactusAPIError, FacturaDuplicadaError, DataError, FacturaPersistenciaError) as exc:
            logger.exception('ventas.facturar.factus_error venta_id=%s', venta_id)
            venta = Venta.objects.get(pk=venta_id)
            factura_error = FacturaElectronica.objects.filter(venta=venta).first()
            warning_code, warning_detail = _factus_error_category(exc)
            http_status, codigo_error = _factus_http_status_and_code(exc)
            estado_electronico = (
                'ERROR_PERSISTENCIA'
                if isinstance(exc, DataError)
                else (estado_electronico_ui(factura_error) if factura_error else 'ERROR_INTEGRACION')
            )
            if isinstance(exc, FactusApiVersionUnavailableError):
                estado_electronico = 'ERROR_INTEGRACION'
            return Response(
                {
                    'ok': False,
                    'message': str(exc),
                    'error_code': codigo_error,
                    'codigo_error': codigo_error,
                    'mensaje_error': str(exc),
                    'warning': warning_code,
                    'warning_detail': warning_detail,
                    'venta_id': venta.id,
                    'venta': VentaDetailSerializer(venta).data,
                    'factura_electronica': (
                        FacturaElectronicaSerializer(factura_error).data
                        if factura_error
                        else None
                    ),
                    'numero_factura': factura_error.number if factura_error else None,
                    'number': factura_error.number if factura_error else None,
                    'estado_local': venta.estado,
                    'estado_venta': venta.estado,
                    'estado_electronico': estado_electronico,
                    'status': (
                        estado_electronico
                        if isinstance(exc, (DataError, FactusApiVersionUnavailableError))
                        else (factura_error.estado_electronico if factura_error else estado_electronico)
                    ),
                    'resultado_electronico': _electronic_outcome(estado_electronico),
                    'cufe': factura_error.cufe if factura_error else '',
                    'uuid': factura_error.uuid if factura_error else '',
                    'reference_code': factura_error.reference_code if factura_error else '',
                    'pdf_disponible': bool(getattr(factura_error, 'pdf_local_path', '')) if factura_error else False,
                    'xml_disponible': bool(getattr(factura_error, 'xml_local_path', '')) if factura_error else False,
                    'correo_enviado': bool(getattr(factura_error, 'correo_enviado', False)) if factura_error else False,
                    'warnings': [{'component': 'facturacion_electronica', 'message': str(exc)}],
                    'pos_ticket': build_pos_ticket_payload(venta, factura_error) if factura_error else None,
                    'factus_sent': False,
                },
                status=http_status,
            )
        except ValidationError:
            raise
        except Exception as exc:
            logger.exception('ventas.facturar.error_no_controlado venta_id=%s', venta_id)
            venta = Venta.objects.get(pk=venta_id)
            factura_error = FacturaElectronica.objects.filter(venta=venta).first()
            return Response(
                {
                    'ok': False,
                    'message': f'Error interno al facturar: {exc}',
                    'error_code': 'ERROR_INTERNO_FACTURACION',
                    'venta_id': venta.id,
                    'numero_factura': None,
                    'number': None,
                    'estado_local': venta.estado,
                    'estado_venta': venta.estado,
                    'estado_electronico': estado_electronico_ui(factura_error) if factura_error else 'ERROR_INTEGRACION',
                    'status': 'ERROR_INTEGRACION',
                    'resultado_electronico': _electronic_outcome(estado_electronico_ui(factura_error) if factura_error else 'ERROR_INTEGRACION'),
                    'pdf_disponible': bool(getattr(factura_error, 'pdf_local_path', '')) if factura_error else False,
                    'xml_disponible': bool(getattr(factura_error, 'xml_local_path', '')) if factura_error else False,
                    'correo_enviado': bool(getattr(factura_error, 'correo_enviado', False)) if factura_error else False,
                    'warnings': [{'component': 'facturacion_electronica', 'message': str(exc)}],
                    'factus_sent': False,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        is_pending = factura.estado_electronico == 'PENDIENTE_REINTENTO'
        is_blocking_pending = factura.codigo_error == 'FACTUS_PENDING_DIAN_BLOCKING'
        resultado_electronico = _electronic_outcome(factura.estado_electronico)
        data = {
            'ok': True,
            'message': (
                'Existe una factura pendiente de validación en Factus/DIAN. Sincronice o espere antes de emitir una nueva factura electrónica.'
                if is_blocking_pending
                else (
                    'La factura ya fue recibida por Factus y quedó pendiente de envío/validación en DIAN.'
                    if is_pending
                    else 'Factura electrónica generada correctamente'
                )
            ),
            'venta_id': venta.id,
            'venta': VentaDetailSerializer(venta).data,
            'factura_electronica': FacturaElectronicaSerializer(factura).data,
            'factura_lista': build_factura_ready_payload(venta, factura),
            'numero_factura': factura.number,
            'number': factura.number,
            'estado_local': venta.estado,
            'estado_venta': venta.estado,
            'estado_electronico': estado_electronico_ui(factura),
            'status': factura.estado_electronico,
            'resultado_electronico': resultado_electronico,
            'cufe': factura.cufe,
            'uuid': factura.uuid,
            'reference_code': factura.reference_code,
            'pos_ticket': build_pos_ticket_payload(venta, factura),
            'factus_sent': False if is_blocking_pending else True,
            'pdf_url': factura.pdf_url,
            'xml_url': factura.xml_url,
            'xml_disponible': bool(factura.xml_local_path),
            'pdf_disponible': bool(factura.pdf_local_path),
            'pdf_subido_factus': factura.pdf_uploaded_to_factus,
            'correo_enviado': factura.correo_enviado,
            'correo_error': factura.ultimo_error_correo,
            'error_code': factura.codigo_error,
            'warnings': warnings,
            'factus_result': (
                'PENDING_DIAN'
                if is_pending
                else 'SUCCESS'
            ),
        }
        return Response(
            data,
            status=status.HTTP_202_ACCEPTED if is_pending else status.HTTP_201_CREATED,
        )

    def perform_create(self, serializer):
        user = self.request.user
        vendedor = serializer.validated_data.get('vendedor')
        if not _is_admin(user):
            vendedor = user
        tipo_comprobante = serializer.validated_data.get('tipo_comprobante')
        estado = 'BORRADOR' if tipo_comprobante == 'FACTURA' else 'COBRADA'
        serializer.save(
            vendedor=vendedor or user,
            creada_por=user,
            estado=estado,
        )

    def create(self, request, *args, **kwargs):
        payload = request.data.copy()
        facturar_directo = bool(payload.pop('facturar_directo', False))
        logger.info(
            'ventas.create.payload user_id=%s facturar_directo=%s payload=%s',
            getattr(request.user, 'id', None),
            facturar_directo,
            payload,
        )
        serializer = self.get_serializer(data=payload)
        if not serializer.is_valid():
            logger.warning(
                'ventas.create.validation_error user_id=%s errors=%s payload=%s',
                getattr(request.user, 'id', None),
                serializer.errors,
                payload,
            )
            raise ValidationError(serializer.errors)
        with transaction.atomic():
            self.perform_create(serializer)
            venta = serializer.instance
            if facturar_directo and venta.tipo_comprobante == 'FACTURA':
                logger.info('ventas.create.cerrar_venta_local venta_id=%s user_id=%s', venta.id, getattr(request.user, 'id', None))
                cerrar_venta_local(venta, request.user)
        detail_serializer = VentaDetailSerializer(venta, context=self.get_serializer_context())
        headers = self.get_success_headers(detail_serializer.data)
        return Response(detail_serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def _puede_editar_venta(self, user, venta):
        """Verifica si el usuario puede editar la venta según su estado."""
        if _is_admin(user):
            return True
        if venta.estado == 'BORRADOR':
            return True
        # Cajeros pueden editar ventas enviadas a caja (para actualizar pago)
        if venta.estado == 'ENVIADA_A_CAJA' and _is_caja(user):
            return True
        return False

    def update(self, request, *args, **kwargs):
        venta = self.get_object()
        if not self._puede_editar_venta(request.user, venta):
            return Response(
                {'error': 'Solo se pueden editar ventas en borrador.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        venta = self.get_object()
        if not self._puede_editar_venta(request.user, venta):
            return Response(
                {'error': 'Solo se pueden editar ventas en borrador.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().partial_update(request, *args, **kwargs)
    
    @action(detail=False, methods=['get'])
    def remisiones_pendientes(self, request):
        """
        Retorna remisiones que aún no se han convertido en facturas.
        Útil para el reporte de "Remisiones por facturar".
        """
        remisiones = self.get_queryset().filter(
            tipo_comprobante='REMISION',
            estado='COBRADA',
            facturas_generadas__isnull=True  # No tiene factura asociada
        )
        
        serializer = VentaListSerializer(remisiones, many=True)
        return Response(serializer.data)


    @action(detail=True, methods=['post'])
    def convertir_a_factura(self, request, pk=None):
        """
        Convierte una remisión en factura electrónica.
        
        POST /api/ventas/{id}/convertir_a_factura/
        """
        try:
            with transaction.atomic():
                remision = (
                    Venta.objects.select_for_update()
                    .select_related('cliente', 'vendedor')
                    .prefetch_related('detalles', 'detalles__producto')
                    .get(pk=pk)
                )

                if remision.tipo_comprobante != 'REMISION':
                    raise ValidationError('Solo se pueden convertir remisiones a facturas.')
                if remision.estado == 'ANULADA':
                    raise ValidationError('No se puede facturar una remisión anulada.')
                if remision.estado not in {'COBRADA', 'FACTURADA'}:
                    raise ValidationError('Solo se pueden facturar remisiones confirmadas.')

                factura_existente = (
                    remision.facturas_generadas
                    .filter(estado__in=['BORRADOR', 'ENVIADA_A_CAJA', 'COBRADA', 'FACTURADA'])
                    .order_by('-id')
                    .first()
                )
                if factura_existente is not None:
                    raise ValidationError(
                        f'La remisión ya fue convertida en la factura {factura_existente.numero_comprobante}.'
                    )

                factura = remision.convertir_a_factura()
                if factura.estado not in {'COBRADA', 'FACTURADA'}:
                    cerrar_venta_local(factura, request.user)

            return self._emitir_factura_electronica(factura.id, request.user)
        except ValidationError as exc:
            return Response({'error': exc.detail}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['post'])
    def anular(self, request, pk=None):
        """
        Anula una venta.
        
        POST /api/ventas/{id}/anular/
        Body: {
            "motivo": "DEVOLUCION_TOTAL",
            "descripcion": "Cliente devolvió la mercancía",
            "devuelve_inventario": true
        }
        """
        motivo = request.data.get('motivo')
        descripcion = request.data.get('descripcion', '')
        devuelve_inventario = _to_bool(request.data.get('devuelve_inventario'), default=True)
        
        if not motivo:
            return Response(
                {'error': 'Debe proporcionar el motivo de anulación'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        with transaction.atomic():
            venta = (
                Venta.objects.select_for_update()
                .select_related('factura_electronica_factus')
                .prefetch_related('detalles', 'detalles__producto')
                .get(pk=pk)
            )
            try:
                anulacion_result = anular_venta(
                    venta,
                    request.user,
                    motivo=motivo,
                    descripcion=descripcion,
                    devuelve_inventario=devuelve_inventario,
                )
            except ValidationError as error:
                return Response({'error': error.detail}, status=status.HTTP_400_BAD_REQUEST)
            except (FactusAPIError, FactusAuthError, FactusValidationError) as exc:
                logger.exception(
                    'No se anuló venta_id=%s porque falló emisión de nota crédito en Factus',
                    venta.id,
                )
                return Response(
                    {
                        'error': 'No fue posible emitir la nota crédito electrónica en Factus.',
                        'detail': str(exc),
                    },
                    status=status.HTTP_502_BAD_GATEWAY,
                )

        serializer = VentaDetailSerializer(venta)
        data = serializer.data
        nota_credito = anulacion_result.get('nota_credito')
        meta = anulacion_result.get('flow_meta', {})
        if nota_credito is not None:
            data['nota_credito_emitida'] = {
                'id': nota_credito.id,
                'number': nota_credito.number,
                'status': nota_credito.estado_local,
            }
        data.update(
            {
                'ok': bool(meta.get('ok', True)),
                'result': meta.get('result', 'accepted'),
                'finalized': bool(meta.get('finalized', True)),
                'business_effects_applied': bool(meta.get('business_effects_applied', False)),
            }
        )
        return Response(data, status=status.HTTP_202_ACCEPTED if meta.get('result') == 'pending_dian' else status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='enviar-a-caja')
    def enviar_a_caja(self, request, pk=None):
        with transaction.atomic():
            venta = (
                Venta.objects.select_for_update()
                .select_related('cliente', 'vendedor')
                .prefetch_related('detalles', 'detalles__producto')
                .get(pk=pk)
            )

            try:
                enviar_venta_a_caja(venta, request.user)
            except ValidationError as error:
                return Response({'error': error.detail}, status=status.HTTP_400_BAD_REQUEST)

        serializer = VentaDetailSerializer(venta)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def facturar(self, request, pk=None):
        """Cierra/cobra venta local e intenta emitir factura electrónica en Factus."""
        logger.info(
            'ventas.facturar.inicio venta_id=%s user_id=%s ruta=/api/ventas/%s/facturar/',
            pk,
            getattr(request.user, 'id', None),
            pk,
        )
        try:
            venta_id = int(pk)
        except (TypeError, ValueError):
            logger.warning('ventas.facturar.validation_error venta_id=%s error=id_invalido', pk)
            return Response({'error': 'Identificador de venta inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            return self._emitir_factura_electronica(venta_id, request.user)
        except ValidationError as exc:
            logger.warning('ventas.facturar.validation_error venta_id=%s error=%s', pk, exc.detail)
            return Response({'error': exc.detail}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'])
    def estadisticas(self, request):
        """
        Retorna estadísticas de ventas.
        
        GET /api/ventas/estadisticas/?fecha_inicio=2025-01-01&fecha_fin=2025-01-31
        """
        fecha_inicio = request.query_params.get('fecha_inicio')
        fecha_fin = request.query_params.get('fecha_fin')
        
        stats = build_cuentas_del_dia_summary(
            fecha_inicio,
            fecha_fin,
            base_queryset=self._base_queryset(),
        )
        ventas = stats.pop('ventas_queryset')

        ventas_por_usuario = (
            ventas.values(
                'vendedor_id',
                'vendedor__first_name',
                'vendedor__last_name',
                'vendedor__username',
            )
            .annotate(
                total_facturas=Count('id', filter=Q(tipo_comprobante='FACTURA')),
                total_remisiones=Count('id', filter=Q(tipo_comprobante='REMISION')),
            )
            .order_by('vendedor__first_name', 'vendedor__last_name', 'vendedor__username')
        )

        facturas_por_usuario = []
        remisiones_por_usuario = []
        for item in ventas_por_usuario:
            nombre = f"{item['vendedor__first_name']} {item['vendedor__last_name']}".strip()
            if not nombre:
                nombre = item['vendedor__username']
            if item['total_facturas'] > 0:
                facturas_por_usuario.append(
                    {'usuario': nombre, 'cuentas': item['total_facturas']}
                )
            if item['total_remisiones'] > 0:
                remisiones_por_usuario.append(
                    {'usuario': nombre, 'cuentas': item['total_remisiones']}
                )

        stats['facturas_por_usuario'] = facturas_por_usuario
        stats['remisiones_por_usuario'] = remisiones_por_usuario
        stats['facturas_detalle'] = VentaListSerializer(
            ventas.filter(tipo_comprobante='FACTURA').order_by('-fecha', '-id'),
            many=True,
            context={'request': request},
        ).data
        stats['remisiones_detalle'] = VentaListSerializer(
            ventas.filter(tipo_comprobante='REMISION').order_by('-fecha', '-id'),
            many=True,
            context={'request': request},
        ).data
        
        return Response(stats)


class CajaViewSet(viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = VentaDetailSerializer

    def get_queryset(self):
        detalles_queryset = DetalleVenta.objects.select_related(
            # Evita consultas por cada detalle y su producto.
            'producto',
            # Pre-carga datos asociados usados en listados/reportes de caja.
            'producto__categoria',
            'producto__proveedor',
        )
        return Venta.objects.select_related(
            'cliente',
            'vendedor',
            'facturada_por',
            'enviada_a_caja_por',
            'factura_electronica_factus',
        ).prefetch_related(
            Prefetch('detalles', queryset=detalles_queryset)
        )

    def _require_caja(self, request):
        if not _is_caja(request.user):
            return Response({'detail': 'No autorizado.'}, status=status.HTTP_403_FORBIDDEN)
        return None

    @action(detail=False, methods=['get'], url_path='pendientes')
    def pendientes(self, request):
        permission_response = self._require_caja(request)
        if permission_response:
            return permission_response

        ventas = self.get_queryset().filter(
            tipo_comprobante='FACTURA',
            estado='ENVIADA_A_CAJA',
            enviada_a_caja_at__isnull=False,
            facturada_at__isnull=True,
            facturada_por__isnull=True,
        )

        fecha = request.query_params.get('fecha')
        if fecha:
            try:
                fecha_dt = datetime.strptime(fecha, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {'error': 'Formato de fecha inválido. Use YYYY-MM-DD.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            ventas = ventas.filter(enviada_a_caja_at__date=fecha_dt)

        ventas = ventas.order_by(
            'enviada_a_caja_at',
            'id',
        )
        serializer = VentaListSerializer(ventas, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'], url_path='detalle')
    def detalle(self, request, pk=None):
        permission_response = self._require_caja(request)
        if permission_response:
            return permission_response

        venta = self.get_object()
        if venta.tipo_comprobante != 'FACTURA' or venta.estado != 'ENVIADA_A_CAJA':
            return Response(
                {'error': 'La venta no está disponible para cargarse en caja.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = VentaDetailSerializer(venta)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def facturar(self, request, pk=None):
        try:
            venta_id = int(pk)
        except (TypeError, ValueError):
            logger.warning(
                'caja.facturar.venta_id_invalido venta_id_raw=%s user_id=%s username=%s',
                pk,
                getattr(request.user, 'id', None),
                getattr(request.user, 'username', None),
            )
            return Response(
                {
                    'ok': False,
                    'message': 'Identificador de venta inválido para facturar en caja.',
                    'error_code': 'VENTA_ID_INVALIDO',
                    'venta_id': None,
                    'factus_sent': False,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        logger.info(
            'caja.facturar.inicio venta_id=%s user_id=%s username=%s ruta=/api/caja/%s/facturar/',
            venta_id,
            getattr(request.user, 'id', None),
            getattr(request.user, 'username', None),
            venta_id,
        )
        permission_response = self._require_caja(request)
        if permission_response:
            logger.warning('caja.facturar.no_autorizado venta_id=%s user_id=%s', venta_id, getattr(request.user, 'id', None))
            return permission_response

        try:
            use_case_result = emit_invoice_use_case(
                venta_id=venta_id,
                triggered_by=request.user,
                enforce_caja_rules=True,
            )
            venta = use_case_result.venta
            factura = use_case_result.factura
            warnings = use_case_result.warnings
            logger.info(
                'caja.facturar.factus_ok venta_id=%s numero=%s estado_electronico=%s cufe=%s',
                venta.id,
                factura.number,
                factura.estado_electronico,
                factura.cufe,
            )
        except ValidationError as error:
            logger.warning('caja.facturar.validacion_error venta_id=%s error=%s', venta_id, error.detail)
            return Response({'error': error.detail}, status=status.HTTP_400_BAD_REQUEST)
        except FacturaDuplicadaError as error:
            factura = FacturaElectronica.objects.filter(venta_id=venta_id).first()
            if factura is None:
                logger.error('caja.facturar.duplicada_sin_registro venta_id=%s error=%s', venta_id, str(error))
                return Response({'error': str(error)}, status=status.HTTP_409_CONFLICT)
            logger.warning('caja.facturar.duplicada_reutilizada venta_id=%s factura=%s', venta_id, factura.number)
        except (FactusValidationError, FactusAuthError, FactusAPIError) as error:
            logger.exception('caja.facturar.factus_error venta_id=%s', venta_id)
            if 'venta' in locals():
                venta.refresh_from_db()
            factura_error = FacturaElectronica.objects.filter(venta_id=venta_id).first()
            http_status, codigo_error = _factus_http_status_and_code(error)
            return Response(
                {
                    'ok': False,
                    'message': str(error),
                    'codigo_error': codigo_error,
                    'mensaje_error': str(error),
                    'venta_id': venta_id,
                    'numero_factura': None,
                    'estado_local': venta.estado if 'venta' in locals() else 'COBRADA',
                    'estado_venta': venta.estado if 'venta' in locals() else 'COBRADA',
                    'estado_electronico': estado_electronico_ui(factura_error) if factura_error else 'ERROR_INTEGRACION',
                    'resultado_electronico': _electronic_outcome(estado_electronico_ui(factura_error) if factura_error else 'ERROR_INTEGRACION'),
                    'cufe': '',
                    'uuid': '',
                    'reference_code': '',
                    'pos_ticket': None,
                    'factus_sent': False,
                    'status': 'ERROR_INTEGRACION',
                },
                status=http_status,
            )
        except Exception as error:
            logger.exception('caja.facturar.error_no_controlado venta_id=%s', venta_id)
            if 'venta' in locals():
                venta.refresh_from_db()
            factura_error = FacturaElectronica.objects.filter(venta_id=venta_id).first()
            return Response(
                {
                    'ok': False,
                    'message': f'Error interno al facturar: {error}',
                    'venta_id': venta_id,
                    'numero_factura': None,
                    'estado_local': venta.estado if 'venta' in locals() else 'COBRADA',
                    'estado_venta': venta.estado if 'venta' in locals() else 'COBRADA',
                    'estado_electronico': estado_electronico_ui(factura_error) if factura_error else 'ERROR_INTEGRACION',
                    'resultado_electronico': _electronic_outcome(estado_electronico_ui(factura_error) if factura_error else 'ERROR_INTEGRACION'),
                    'status': 'ERROR_INTEGRACION',
                    'factus_sent': False,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        serializer = VentaDetailSerializer(venta)
        logger.info(
            'caja.facturar.fin_ok venta_id=%s numero=%s estado_local=%s estado_electronico=%s',
            venta.id,
            factura.number,
            venta.estado,
            factura.estado_electronico,
        )
        resultado_electronico = _electronic_outcome(factura.estado_electronico)
        return Response(
            {
                'ok': True,
                'message': 'Factura electrónica emitida correctamente en Factus.',
                'venta_id': venta.id,
                'venta': serializer.data,
                'factura_electronica': FacturaElectronicaSerializer(factura).data,
                'factura_lista': build_factura_ready_payload(venta, factura),
                'numero_factura': factura.number,
                'estado_local': venta.estado,
                'estado_venta': venta.estado,
                'estado_electronico': estado_electronico_ui(factura),
                'status': factura.estado_electronico,
                'resultado_electronico': resultado_electronico,
                'cufe': factura.cufe,
                'uuid': factura.uuid,
                'reference_code': factura.reference_code,
                'send_email': factura.send_email_enabled,
                'pos_ticket': build_pos_ticket_payload(venta, factura),
                'factus_sent': False if is_blocking_pending else True,
                'errores': [],
                'warnings': warnings,
                'xml_disponible': bool(factura.xml_local_path),
                'pdf_disponible': bool(factura.pdf_local_path),
                'email_content_available': bool(factura.email_zip_local_path or factura.email_subject),
                'correo_enviado': factura.correo_enviado,
            }
        )


class SolicitudDescuentoViewSet(viewsets.ModelViewSet):
    """ViewSet para solicitudes de descuento"""
    serializer_class = SolicitudDescuentoSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['estado', 'vendedor', 'aprobador']
    search_fields = ['vendedor__username', 'aprobador__username']
    ordering_fields = ['created_at', 'updated_at']
    ordering = ['-created_at']

    def get_queryset(self):
        user = self.request.user
        base_queryset = SolicitudDescuento.objects.select_related('vendedor', 'aprobador')
        if user.is_superuser or user.is_staff or getattr(user, 'tipo_usuario', None) == 'ADMIN':
            return base_queryset.filter(aprobador=user)
        return base_queryset.filter(vendedor=user)

    def perform_create(self, serializer):
        aprobador = serializer.validated_data.get('aprobador')
        if not aprobador or not (
            aprobador.is_superuser
            or aprobador.is_staff
            or getattr(aprobador, 'tipo_usuario', None) == 'ADMIN'
        ):
            raise ValidationError({'aprobador': 'Aprobador inválido.'})
        serializer.save(vendedor=self.request.user)

    def update(self, request, *args, **kwargs):
        if request.user != self.get_object().aprobador:
            return Response({'detail': 'No autorizado.'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        if request.user != self.get_object().aprobador:
            return Response({'detail': 'No autorizado.'}, status=status.HTTP_403_FORBIDDEN)
        return super().partial_update(request, *args, **kwargs)
