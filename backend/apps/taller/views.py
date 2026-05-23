from decimal import Decimal, InvalidOperation
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django_filters.rest_framework import DjangoFilterBackend

from apps.inventario.models import MovimientoInventario, Producto
from apps.ventas.models import DetalleVenta, Venta
from apps.ventas.services.calculo_venta import recalcular_totales_venta
from .models import Mecanico, Moto, OrdenTaller, OrdenRepuesto
from .serializers import MecanicoSerializer, MotoSerializer, OrdenTallerSerializer


class MecanicoViewSet(viewsets.ModelViewSet):
    queryset = Mecanico.objects.all()
    serializer_class = MecanicoSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['is_active']
    search_fields = ['nombre', 'telefono', 'email', 'ciudad']
    ordering_fields = ['nombre', 'created_at']
    ordering = ['nombre']


class MotoViewSet(viewsets.ModelViewSet):
    queryset = Moto.objects.filter(is_active=True).select_related('mecanico', 'proveedor', 'cliente')
    serializer_class = MotoSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['mecanico', 'proveedor', 'cliente']
    search_fields = ['placa', 'marca', 'modelo', 'cliente__nombre']
    ordering_fields = ['placa', 'marca', 'created_at']
    ordering = ['placa']

    def destroy(self, request, *args, **kwargs):
        """Realiza eliminación lógica para conservar relaciones de órdenes."""
        instance = self.get_object()
        instance.soft_delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrdenTallerViewSet(viewsets.ModelViewSet):
    UNIDADES_DECIMALES = {'KG', 'LT', 'MT'}

    queryset = OrdenTaller.objects.all()
    serializer_class = OrdenTallerSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['estado', 'mecanico', 'moto']
    search_fields = ['moto__placa', 'moto__marca', 'mecanico__nombre']
    ordering_fields = ['created_at', 'estado']
    ordering = ['-created_at']

    def get_queryset(self):
        return OrdenTaller.objects.select_related(
            # Evita N+1 para datos principales de la orden.
            'moto',
            'mecanico',
            'venta',
        ).prefetch_related(
            # Evita N+1 en repuestos y acceso al producto por línea.
            'repuestos__producto',
            # Pre-carga relaciones comunes del producto usado en serialización/listados.
            'repuestos__producto__categoria',
            'repuestos__producto__proveedor',
        )

    @staticmethod
    def _facturar_orden_en_transaccion(orden, user, tipo_comprobante):
        if orden.estado == 'FACTURADO':
            raise ValueError('La orden ya está facturada')
        if not orden.moto.cliente:
            raise ValueError('La moto no tiene cliente asignado')

        repuestos = list(orden.repuestos.select_related('producto').all())
        if not repuestos:
            raise ValueError('La orden no tiene repuestos asociados')

        detalles = []

        for repuesto in repuestos:
            producto = repuesto.producto
            detalles.append({
                'producto': producto,
                'cantidad': repuesto.cantidad,
                'precio_unitario': repuesto.precio_unitario,
                'descuento_unitario': Decimal('0'),
                'iva_porcentaje': Decimal(producto.iva_porcentaje),
            })

        totales = recalcular_totales_venta(
            detalles_data=detalles,
            descuento_porcentaje=Decimal('0'),
            descuento_valor=Decimal('0'),
            efectivo_recibido=None,
        )

        venta = Venta.objects.create(
            tipo_comprobante=tipo_comprobante,
            cliente=orden.moto.cliente,
            vendedor=user,
            subtotal=totales['subtotal'],
            descuento_porcentaje=Decimal('0'),
            descuento_valor=Decimal('0'),
            iva=totales['iva'],
            total=totales['total'],
            medio_pago='EFECTIVO',
            efectivo_recibido=totales['total'],
            cambio=Decimal('0'),
            observaciones=f"Venta generada desde orden de taller {orden.id}",
            estado='COBRADA',
            facturada_por=user,
            facturada_at=timezone.now(),
            inventario_ya_afectado=True,
        )

        for detalle in detalles:
            DetalleVenta.objects.create(
                venta=venta,
                producto=detalle['producto'],
                cantidad=detalle['cantidad'],
                precio_unitario=detalle['precio_unitario'],
                descuento_unitario=detalle['descuento_unitario'],
                iva_porcentaje=detalle['iva_porcentaje'],
                subtotal=detalle['subtotal'],
                total=detalle['total'],
            )

        orden.estado = 'FACTURADO'
        orden.fecha_entrega = timezone.now()
        orden.venta = venta
        orden.save(update_fields=['estado', 'fecha_entrega', 'venta', 'updated_at'])

        return orden

    @action(detail=True, methods=['post'])
    def agregar_repuesto(self, request, pk=None):
        orden = self.get_object()
        producto_id = request.data.get('producto')
        cantidad = request.data.get('cantidad', 1)

        if not producto_id:
            return Response({'error': 'Debe proporcionar el producto'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            cantidad = Decimal(str(cantidad))
            if cantidad <= 0:
                raise ValueError
        except (InvalidOperation, TypeError, ValueError):
            return Response({'error': 'Cantidad inválida'}, status=status.HTTP_400_BAD_REQUEST)

        stock_anterior = None
        stock_actual = None
        stock_negativo = False

        with transaction.atomic():
            try:
                producto = Producto.objects.select_for_update().get(pk=producto_id, is_active=True)
            except Producto.DoesNotExist:
                return Response({'error': 'Producto no encontrado'}, status=status.HTTP_404_NOT_FOUND)

            permite_decimales = producto.unidad_medida in self.UNIDADES_DECIMALES
            if not permite_decimales and cantidad != cantidad.quantize(Decimal('1')):
                return Response(
                    {'error': 'Para esta unidad de medida solo se permiten enteros'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            repuesto, created = OrdenRepuesto.objects.get_or_create(
                orden=orden,
                producto=producto,
                defaults={
                    'cantidad': cantidad,
                    'precio_unitario': producto.precio_venta,
                    'subtotal': Decimal('0'),
                }
            )
            if not created:
                repuesto.cantidad += cantidad
                repuesto.precio_unitario = producto.precio_venta
                repuesto.save()

            if not producto.es_servicio:
                stock_anterior = producto.stock
                cantidad_movimiento = -abs(cantidad)
                stock_nuevo = stock_anterior + cantidad_movimiento
                stock_actual = stock_nuevo
                stock_negativo = stock_nuevo < 0

                MovimientoInventario.objects.create(
                    producto=producto,
                    tipo='SALIDA',
                    cantidad=cantidad_movimiento,
                    stock_anterior=stock_anterior,
                    stock_nuevo=stock_nuevo,
                    costo_unitario=producto.precio_costo,
                    usuario=request.user,
                    referencia=f"Orden taller #{orden.id}",
                    observaciones="Salida por orden de taller"
                )
                producto.stock = stock_nuevo
                producto.save(update_fields=['stock', 'updated_at'], touch_ultima_compra=False)

        serializer = OrdenTallerSerializer(orden)
        response_data = {
            **serializer.data,
            'mensaje': 'Repuesto agregado correctamente',
            'stock_anterior': stock_anterior,
            'stock_actual': stock_actual,
            'stock_negativo': stock_negativo,
        }
        return Response(response_data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'])
    def quitar_repuesto(self, request, pk=None):
        orden = self.get_object()
        repuesto_id = request.data.get('repuesto_id')
        producto_id = request.data.get('producto')

        if repuesto_id:
            repuestos = OrdenRepuesto.objects.select_related('producto').filter(
                pk=repuesto_id, orden=orden
            )
        elif producto_id:
            repuestos = OrdenRepuesto.objects.select_related('producto').filter(
                orden=orden, producto_id=producto_id
            )
        else:
            return Response({'error': 'Debe indicar repuesto_id o producto'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            productos_ids = [repuesto.producto_id for repuesto in repuestos if not repuesto.producto.es_servicio]
            productos = {
                producto.id: producto
                for producto in Producto.objects.select_for_update().filter(id__in=productos_ids)
            }
            for repuesto in repuestos:
                producto = productos.get(repuesto.producto_id) or repuesto.producto
                if producto.es_servicio:
                    continue
                stock_anterior = producto.stock
                stock_nuevo = stock_anterior + repuesto.cantidad
                MovimientoInventario.objects.create(
                    producto=producto,
                    tipo='DEVOLUCION',
                    cantidad=repuesto.cantidad,
                    stock_anterior=stock_anterior,
                    stock_nuevo=stock_nuevo,
                    costo_unitario=producto.precio_costo,
                    usuario=request.user,
                    referencia=f"Orden taller #{orden.id}",
                    observaciones="Devolución por retiro de repuesto"
                )
                producto.stock = stock_nuevo
                producto.save(update_fields=['stock', 'updated_at'], touch_ultima_compra=False)
            repuestos.delete()

        serializer = OrdenTallerSerializer(orden)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'])
    def facturar(self, request, pk=None):
        tipo_comprobante = request.data.get('tipo_comprobante', 'REMISION')
        if tipo_comprobante not in ['REMISION', 'FACTURA']:
            return Response({'error': 'Tipo de comprobante inválido'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            orden = (
                OrdenTaller.objects.select_for_update()
                .select_related('moto', 'moto__cliente')
                .prefetch_related('repuestos', 'repuestos__producto')
                .get(pk=pk)
            )
            try:
                orden = self._facturar_orden_en_transaccion(orden, request.user, tipo_comprobante)
            except ValueError as error:
                return Response({'error': str(error)}, status=status.HTTP_400_BAD_REQUEST)

        serializer = OrdenTallerSerializer(orden)
        return Response(serializer.data, status=status.HTTP_201_CREATED)
