"""Cliente unificado para la API de Factus."""

from __future__ import annotations

import logging
import base64
from datetime import timedelta
from urllib.parse import urlparse
from typing import Any

import requests
from decouple import config
from django.utils import timezone

from apps.facturacion_electronica.models import FactusToken
from apps.facturacion.services.factus_endpoints import get_endpoint, resolve_api_version
from apps.facturacion.services.factus_environment import (
    resolve_factus_base_url,
    resolve_factus_environment,
)

logger = logging.getLogger(__name__)


class FactusAuthError(Exception):
    """Error de autenticación OAuth contra Factus."""


class FactusAPIError(Exception):
    """Error de comunicación o respuesta de la API de Factus."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        provider_detail: str = '',
        provider_payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.provider_detail = provider_detail
        self.provider_payload = provider_payload or {}


class FactusPendingDianError(FactusAPIError):
    """Conflicto 409 por documento pendiente de envío/validación ante DIAN."""


class FactusPendingCreditNoteError(FactusAPIError):
    """Conflicto 409 por nota crédito pendiente de envío/validación ante DIAN."""


class FactusApiVersionUnavailableError(FactusAPIError):
    """La cuenta no tiene habilitada la API versionada requerida."""


class FactusValidationError(Exception):
    """Error de validación de datos para emitir una factura."""


class FactusClient:
    def __init__(self) -> None:
        def _optional_endpoint(name: str) -> str:
            try:
                return get_endpoint(name, api_version=self.api_version)
            except KeyError:
                return ''

        self.base_url = self._resolve_factus_base_url()
        self.environment = resolve_factus_environment()
        self.api_version = resolve_api_version()
        self.auth_path = config('FACTUS_AUTH_PATH', default='/oauth/token')
        self.refresh_token_path = config('FACTUS_REFRESH_TOKEN_PATH', default='/oauth/token')
        self.invoice_path = config('FACTUS_INVOICE_PATH', default=get_endpoint('bill_validate', api_version=self.api_version))
        self.bills_list_path = config('FACTUS_BILLS_LIST_PATH', default=get_endpoint('bill_list', api_version=self.api_version))
        self.bill_show_path = config('FACTUS_BILL_SHOW_PATH', default=get_endpoint('bill_show', api_version=self.api_version))
        self.bill_download_pdf_path = config('FACTUS_BILL_DOWNLOAD_PDF_PATH', default=get_endpoint('bill_download_pdf', api_version=self.api_version))
        self.bill_download_xml_path = config('FACTUS_BILL_DOWNLOAD_XML_PATH', default=get_endpoint('bill_download_xml', api_version=self.api_version))
        self.bill_email_content_path = config(
            'FACTUS_BILL_EMAIL_CONTENT_PATH',
            default=get_endpoint('bill_email_content', api_version=self.api_version),
        )
        self.bill_send_email_path = config('FACTUS_BILL_SEND_EMAIL_PATH', default=get_endpoint('bill_send_email', api_version=self.api_version))
        self.bill_custom_pdf_upload_path = config(
            'FACTUS_BILL_CUSTOM_PDF_UPLOAD_PATH',
            default=get_endpoint('bill_custom_pdf_upload', api_version=self.api_version),
        )
        self.bill_delete_by_reference_path = config(
            'FACTUS_BILL_DELETE_BY_REFERENCE_PATH',
            default=get_endpoint('bill_delete_reference', api_version=self.api_version),
        )
        self.credit_note_path = config('FACTUS_CREDIT_NOTE_PATH', default=get_endpoint('credit_note_validate', api_version=self.api_version))
        self.credit_notes_list_path = config('FACTUS_CREDIT_NOTES_LIST_PATH', default=get_endpoint('credit_note_list', api_version=self.api_version))
        self.credit_note_show_path = config('FACTUS_CREDIT_NOTE_SHOW_PATH', default=get_endpoint('credit_note_show', api_version=self.api_version))
        self.credit_note_download_pdf_path = config(
            'FACTUS_CREDIT_NOTE_DOWNLOAD_PDF_PATH',
            default=get_endpoint('credit_note_download_pdf', api_version=self.api_version),
        )
        self.credit_note_download_xml_path = config(
            'FACTUS_CREDIT_NOTE_DOWNLOAD_XML_PATH',
            default=get_endpoint('credit_note_download_xml', api_version=self.api_version),
        )
        self.credit_note_email_content_path = config(
            'FACTUS_CREDIT_NOTE_EMAIL_CONTENT_PATH',
            default=get_endpoint('credit_note_email_content', api_version=self.api_version),
        )
        self.credit_note_send_email_path = config(
            'FACTUS_CREDIT_NOTE_SEND_EMAIL_PATH',
            default=get_endpoint('credit_note_send_email', api_version=self.api_version),
        )
        self.credit_note_delete_by_reference_path = config(
            'FACTUS_CREDIT_NOTE_DELETE_BY_REFERENCE_PATH',
            default=get_endpoint('credit_note_delete_reference', api_version=self.api_version),
        )
        self.support_document_validate_path = config(
            'FACTUS_SUPPORT_DOCUMENT_VALIDATE_PATH',
            default=get_endpoint('support_document_validate', api_version=self.api_version),
        )
        self.support_documents_list_path = config('FACTUS_SUPPORT_DOCUMENTS_LIST_PATH', default=get_endpoint('support_document_list', api_version=self.api_version))
        self.support_document_show_path = config('FACTUS_SUPPORT_DOCUMENT_SHOW_PATH', default=get_endpoint('support_document_show', api_version=self.api_version))
        self.support_document_download_pdf_path = config(
            'FACTUS_SUPPORT_DOCUMENT_DOWNLOAD_PDF_PATH',
            default=get_endpoint('support_document_download_pdf', api_version=self.api_version),
        )
        self.support_document_download_xml_path = config(
            'FACTUS_SUPPORT_DOCUMENT_DOWNLOAD_XML_PATH',
            default=get_endpoint('support_document_download_xml', api_version=self.api_version),
        )
        self.support_document_delete_by_reference_path = config(
            'FACTUS_SUPPORT_DOCUMENT_DELETE_BY_REFERENCE_PATH',
            default=get_endpoint('support_document_delete_reference', api_version=self.api_version),
        )
        self.support_adjustment_note_validate_path = config(
            'FACTUS_SUPPORT_ADJUSTMENT_NOTE_VALIDATE_PATH',
            default=get_endpoint('support_adjustment_validate', api_version=self.api_version),
        )
        self.support_adjustment_notes_list_path = config(
            'FACTUS_SUPPORT_ADJUSTMENT_NOTES_LIST_PATH',
            default=get_endpoint('support_adjustment_list', api_version=self.api_version),
        )
        self.support_adjustment_note_show_path = config(
            'FACTUS_SUPPORT_ADJUSTMENT_NOTE_SHOW_PATH',
            default=get_endpoint('support_adjustment_show', api_version=self.api_version),
        )
        self.support_adjustment_note_download_pdf_path = config(
            'FACTUS_SUPPORT_ADJUSTMENT_NOTE_DOWNLOAD_PDF_PATH',
            default=get_endpoint('support_adjustment_download_pdf', api_version=self.api_version),
        )
        self.support_adjustment_note_download_xml_path = config(
            'FACTUS_SUPPORT_ADJUSTMENT_NOTE_DOWNLOAD_XML_PATH',
            default=get_endpoint('support_adjustment_download_xml', api_version=self.api_version),
        )
        self.support_adjustment_note_delete_by_reference_path = config(
            'FACTUS_SUPPORT_ADJUSTMENT_NOTE_DELETE_BY_REFERENCE_PATH',
            default=get_endpoint('support_adjustment_delete_reference', api_version=self.api_version),
        )
        self.numbering_ranges_path = config('FACTUS_NUMBERING_RANGES_PATH', default=get_endpoint('numbering_ranges', api_version=self.api_version))
        self.numbering_range_show_path = config(
            'FACTUS_NUMBERING_RANGE_SHOW_PATH',
            default=get_endpoint('numbering_range_show', api_version=self.api_version),
        )
        self.numbering_range_create_path = config(
            'FACTUS_NUMBERING_RANGE_CREATE_PATH',
            default=get_endpoint('numbering_range_create', api_version=self.api_version),
        )
        self.numbering_range_delete_path = config(
            'FACTUS_NUMBERING_RANGE_DELETE_PATH',
            default=get_endpoint('numbering_range_delete', api_version=self.api_version),
        )
        self.numbering_range_update_path = config(
            'FACTUS_NUMBERING_RANGE_UPDATE_PATH',
            default=get_endpoint('numbering_range_update_current', api_version=self.api_version),
        )
        self.numbering_ranges_dian_path = config(
            'FACTUS_NUMBERING_RANGES_DIAN_PATH',
            default=get_endpoint('numbering_ranges_dian', api_version=self.api_version),
        )
        self.bill_events_path = config('FACTUS_BILL_EVENTS_PATH', default=get_endpoint('bill_events', api_version=self.api_version))
        self.bill_tacit_acceptance_path = config(
            'FACTUS_BILL_TACIT_ACCEPTANCE_PATH',
            default=get_endpoint('bill_tacit_acceptance', api_version=self.api_version),
        )
        self.bill_email_template_path = config(
            'FACTUS_BILL_EMAIL_TEMPLATE_PATH',
            default=get_endpoint('bill_email_template', api_version=self.api_version),
        )
        self.company_show_path = config('FACTUS_COMPANY_SHOW_PATH', default=get_endpoint('company_show', api_version=self.api_version))
        self.company_update_path = config('FACTUS_COMPANY_UPDATE_PATH', default=get_endpoint('company_update', api_version=self.api_version))
        self.company_update_logo_path = config('FACTUS_COMPANY_UPDATE_LOGO_PATH', default=get_endpoint('company_update_logo', api_version=self.api_version))
        self.tributes_path = config('FACTUS_TRIBUTES_PATH', default=get_endpoint('tributes_products', api_version=self.api_version))
        self.measurement_units_path = config('FACTUS_MEASUREMENT_UNITS_PATH', default=get_endpoint('unit_measures', api_version=self.api_version))
        self.countries_path = config('FACTUS_COUNTRIES_PATH', default=get_endpoint('countries', api_version=self.api_version))
        self.municipalities_path = config('FACTUS_MUNICIPALITIES_PATH', default=get_endpoint('municipalities', api_version=self.api_version))
        self.reference_tables_path = config('FACTUS_REFERENCE_TABLES_PATH', default=get_endpoint('reference_tables', api_version=self.api_version))
        self.customers_lookup_path = config('FACTUS_CUSTOMERS_LOOKUP_PATH', default=get_endpoint('customers_lookup', api_version=self.api_version))
        self.document_receptions_path = config('FACTUS_DOCUMENT_RECEPTIONS_PATH', default=get_endpoint('document_receptions', api_version=self.api_version))
        self.subscriptions_path = config('FACTUS_SUBSCRIPTIONS_PATH', default=get_endpoint('subscriptions', api_version=self.api_version))
        self.document_download_xml_attached_path = config(
            'FACTUS_DOCUMENT_DOWNLOAD_XML_ATTACHED_PATH',
            default=_optional_endpoint('document_download_xml_attached'),
        )

        # Alias internos temporales para mantener compatibilidad en módulos/tests existentes.
        self.refresh_path = self.refresh_token_path
        self.credit_note_list_path = self.credit_notes_list_path
        self.credit_note_delete_path = self.credit_note_delete_by_reference_path
        self.support_document_path = self.support_document_validate_path
        self.support_document_list_path = self.support_documents_list_path
        self.support_document_delete_path = self.support_document_delete_by_reference_path
        self.support_document_adjustment_path = self.support_adjustment_note_validate_path
        self.numbering_ranges_show_path = self.numbering_range_show_path
        self.numbering_ranges_delete_path = self.numbering_range_delete_path
        self.numbering_ranges_update_current_path = self.numbering_range_update_path
        self.numbering_ranges_software_path = self.numbering_ranges_dian_path
        self.invoice_show_path = self.bill_show_path
        self.invoice_list_path = self.bills_list_path
        self.invoice_download_xml_path = self.bill_download_xml_path
        self.invoice_download_pdf_path = self.bill_download_pdf_path
        self.validate_timeout_seconds = int(
            config('FACTUS_VALIDATE_TIMEOUT', default=config('FACTUS_VALIDATE_TIMEOUT_SECONDS', default=8))
        )
        self.default_timeout_seconds = int(config('FACTUS_DEFAULT_TIMEOUT_SECONDS', default=45))
        self.download_timeout_seconds = int(
            config('FACTUS_DOWNLOAD_TIMEOUT', default=config('FACTUS_DOWNLOAD_TIMEOUT_SECONDS', default=45))
        )
        self.invoice_events_path = self.bill_events_path
        self.invoice_tacit_acceptance_path = self.bill_tacit_acceptance_path
        self.invoice_delete_path = self.bill_delete_by_reference_path
        self.invoice_send_email_path = self.bill_send_email_path
        self.invoice_email_content_path = self.bill_email_content_path
        self.invoice_email_template_path = self.bill_email_template_path
        self.invoice_custom_pdf_upload_path = self.bill_custom_pdf_upload_path
        self.client_id = config('FACTUS_CLIENT_ID', default='')
        self.client_secret = config('FACTUS_CLIENT_SECRET', default='')
        self.username = config('FACTUS_USERNAME', default='')
        self.password = config('FACTUS_PASSWORD', default='')
        logger.info(
            'factus.client.credit_note.endpoints environment=%s create=%s list=%s show=%s',
            self.environment,
            self.credit_note_path,
            self.credit_notes_list_path,
            self.credit_note_show_path,
        )

    def _resolve_factus_base_url(self) -> str:
        return resolve_factus_base_url()

    def get_effective_environment(self) -> str:
        return self.environment

    def _auth_payload(self) -> dict[str, str]:
        return {
            'grant_type': 'password',
            'client_id': self.client_id,
            'client_secret': self.client_secret,
            'username': self.username,
            'password': self.password,
        }

    def _refresh_payload(self, refresh_token: str) -> dict[str, str]:
        return {
            'grant_type': 'refresh_token',
            'client_id': self.client_id,
            'client_secret': self.client_secret,
            'refresh_token': refresh_token,
        }

    def authenticate(self) -> FactusToken:
        auth_url = f'{self.base_url}{self.auth_path}'
        try:
            response = requests.post(
                auth_url,
                data=self._auth_payload(),
                headers={'Accept': 'application/json'},
                timeout=30,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            logger.exception('Error autenticando con Factus.')
            raise FactusAuthError('No fue posible autenticarse con Factus.') from exc
        except ValueError as exc:
            logger.exception('Factus devolvió JSON inválido en OAuth.')
            raise FactusAuthError('Factus devolvió una respuesta inválida en autenticación.') from exc

        access_token = payload.get('access_token')
        if not access_token:
            logger.error('Respuesta OAuth sin access_token: %s', payload)
            raise FactusAuthError('Factus no devolvió access_token válido.')

        expires_in = int(payload.get('expires_in', 0) or 0)
        refresh_expires_in = int(payload.get('refresh_expires_in', 0) or 0)
        refresh_token = str(payload.get('refresh_token', '') or '')
        token = FactusToken.objects.create(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type=payload.get('token_type', 'Bearer'),
            expires_in=expires_in,
            refresh_expires_in=refresh_expires_in,
            expires_at=timezone.now() + timedelta(seconds=max(expires_in - 60, 0)),
            refresh_expires_at=(
                timezone.now() + timedelta(seconds=max(refresh_expires_in - 60, 0))
                if refresh_expires_in > 0
                else None
            ),
            scope=payload.get('scope', ''),
            is_active=True,
        )
        FactusToken.objects.exclude(pk=token.pk).update(is_active=False)
        return token

    def refresh(self, token: FactusToken) -> FactusToken:
        refresh_token = str(token.refresh_token or '').strip()
        if not refresh_token:
            return self.authenticate()
        if token.refresh_expires_at and token.refresh_expires_at <= timezone.now():
            return self.authenticate()

        refresh_url = f'{self.base_url}{self.refresh_token_path}'
        try:
            response = requests.post(
                refresh_url,
                data=self._refresh_payload(refresh_token),
                headers={'Accept': 'application/json'},
                timeout=30,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            logger.warning('Refresh token Factus falló, se intentará authenticate().')
            return self.authenticate()
        except ValueError:
            logger.warning('Refresh token Factus devolvió JSON inválido, se intentará authenticate().')
            return self.authenticate()

        access_token = payload.get('access_token')
        if not access_token:
            logger.warning('Refresh token Factus sin access_token, se intentará authenticate().')
            return self.authenticate()

        expires_in = int(payload.get('expires_in', 0) or 0)
        refresh_expires_in = int(payload.get('refresh_expires_in', 0) or 0)
        new_token = FactusToken.objects.create(
            access_token=access_token,
            refresh_token=str(payload.get('refresh_token', refresh_token) or refresh_token),
            token_type=payload.get('token_type', 'Bearer'),
            expires_in=expires_in,
            refresh_expires_in=refresh_expires_in,
            expires_at=timezone.now() + timedelta(seconds=max(expires_in - 60, 0)),
            refresh_expires_at=(
                timezone.now() + timedelta(seconds=max(refresh_expires_in - 60, 0))
                if refresh_expires_in > 0
                else None
            ),
            scope=payload.get('scope', ''),
            is_active=True,
        )
        FactusToken.objects.exclude(pk=new_token.pk).update(is_active=False)
        return new_token

    def get_valid_token(self) -> str:
        token = (
            FactusToken.objects.filter(is_active=True)
            .order_by('-created_at')
            .first()
        )
        if token is None:
            token = self.authenticate()
        elif token.expires_at <= timezone.now():
            token = self.refresh(token)
        return token.access_token

    def request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        token = self.get_valid_token()
        url = f"{self.base_url}{path}"
        headers = kwargs.pop('headers', {})
        headers.setdefault('Authorization', f'Bearer {token}')
        headers.setdefault('Accept', 'application/json')

        try:
            timeout = kwargs.pop('timeout', self.default_timeout_seconds)
            response = requests.request(method=method, url=url, headers=headers, timeout=timeout, **kwargs)
            if response.status_code == 401:
                token = self.authenticate().access_token
                headers['Authorization'] = f'Bearer {token}'
                response = requests.request(method=method, url=url, headers=headers, timeout=timeout, **kwargs)
            response.raise_for_status()
            return response.json()
        except requests.HTTPError as exc:
            response = exc.response
            status_code = getattr(response, 'status_code', None)
            provider_detail = ''
            provider_payload: dict[str, Any] | None = None
            if response is not None:
                try:
                    parsed = response.json()
                    if isinstance(parsed, dict):
                        provider_payload = parsed
                    provider_detail = str(parsed)
                except ValueError:
                    provider_detail = (response.text or '').strip()
            provider_detail = provider_detail[:500]
            logger.warning(
                'Factus rechazó request endpoint=%s method=%s status_code=%s body=%s',
                path,
                method,
                status_code,
                provider_detail,
            )
            detail_suffix = f' Detalle: {provider_detail}' if provider_detail else ''
            pending_message = ''
            if provider_payload:
                pending_message = str(provider_payload.get('message', '') or '').strip().lower()
            if status_code == 409 and 'factura pendiente por enviar a la dian' in pending_message:
                raise FactusPendingDianError(
                    f'Factus reportó la factura pendiente en DIAN.{detail_suffix}',
                    status_code=status_code,
                    provider_detail=provider_detail,
                    provider_payload=provider_payload,
                ) from exc
            if status_code == 409 and (
                'nota crédito pendiente por enviar a la dian' in pending_message
                or 'nota credito pendiente por enviar a la dian' in pending_message
            ):
                raise FactusPendingCreditNoteError(
                    f'Factus reportó una nota crédito pendiente en DIAN.{detail_suffix}',
                    status_code=status_code,
                    provider_detail=provider_detail,
                    provider_payload=provider_payload,
                ) from exc
            if status_code == 403 and 'version de api no disponible para esta empresa' in pending_message:
                raise FactusApiVersionUnavailableError(
                    'La cuenta de Factus respondió que la API V2 no está disponible para esta empresa. '
                    'Verifique con Factus si las credenciales sandbox/producción tienen acceso a V2.',
                    status_code=403,
                    provider_detail=provider_detail,
                    provider_payload=provider_payload,
                ) from exc
            raise FactusAPIError(
                f'Factus rechazó la factura.{detail_suffix}',
                status_code=status_code,
                provider_detail=provider_detail,
                provider_payload=provider_payload,
            ) from exc
        except requests.RequestException as exc:
            logger.exception('Error invocando Factus endpoint=%s method=%s', path, method)
            raise FactusAPIError('No fue posible comunicarse con Factus.') from exc
        except ValueError as exc:
            logger.exception('JSON inválido de Factus endpoint=%s method=%s', path, method)
            raise FactusAPIError('Factus devolvió una respuesta inválida.') from exc

    def download_resource(self, url_or_path: str) -> tuple[bytes, bool]:
        """Descarga recurso binario autenticado con token Factus.

        Retorna: (contenido, token_refrescado_por_401)
        """
        parsed = urlparse(url_or_path)
        path = f'{parsed.path}?{parsed.query}' if parsed.query else parsed.path
        if parsed.scheme and parsed.netloc:
            url = url_or_path
        else:
            url = f'{self.base_url}{path}'

        token = self.get_valid_token()
        headers = {
            'Authorization': f'Bearer {token}',
            'Accept': '*/*',
        }
        refreshed = False
        try:
            response = requests.get(url, headers=headers, timeout=45)
            if response.status_code == 401:
                refreshed = True
                token = self.authenticate().access_token
                headers['Authorization'] = f'Bearer {token}'
                response = requests.get(url, headers=headers, timeout=45)
            response.raise_for_status()
            return response.content, refreshed
        except requests.HTTPError as exc:
            status_code = getattr(exc.response, 'status_code', None)
            body = (exc.response.text or '')[:500] if exc.response is not None else ''
            logger.warning('Factus rechazó descarga endpoint=%s status=%s body=%s', path, status_code, body)
            raise FactusAPIError(
                'Factus rechazó la descarga.',
                status_code=status_code,
                provider_detail=body,
            ) from exc
        except requests.RequestException as exc:
            logger.exception('Error descargando recurso Factus endpoint=%s', path)
            raise FactusAPIError('No fue posible descargar el recurso en Factus.') from exc

    def create_and_validate_invoice(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not payload.get('items'):
            raise FactusValidationError('La factura no contiene ítems para enviar a Factus.')
        return self.request('POST', self.invoice_path, json=payload, timeout=self.validate_timeout_seconds)

    def send_invoice(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Alias legacy: usar create_and_validate_invoice."""
        return self.create_and_validate_invoice(payload)


    def send_credit_note(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not payload.get('items'):
            raise FactusValidationError('La nota crédito no contiene ítems para enviar a Factus.')
        return self.request('POST', self.credit_note_path, json=payload)

    def create_and_validate_credit_note(self, payload: dict[str, Any]) -> dict[str, Any]:
        logger.info(
            'factus.credit_note.create request_path=%s reference_code=%s numbering_range_id=%s',
            self.credit_note_path,
            payload.get('reference_code'),
            payload.get('numbering_range_id'),
        )
        return self.send_credit_note(payload)

    def list_credit_notes(self, **params: Any) -> dict[str, Any]:
        raw_params = params or {}
        translated_params: dict[str, Any] = {}
        mapping = {
            'reference_code': 'filter[reference_code]',
            'number': 'filter[number]',
            'status': 'filter[status]',
            'prefix': 'filter[prefix]',
            'identification': 'filter[identification]',
            'names': 'filter[names]',
        }
        for key, value in raw_params.items():
            if value in (None, ''):
                continue
            translated_params[mapping.get(key, key)] = value
        logger.info(
            'factus.credit_note.list request_path=%s params=%s',
            self.credit_notes_list_path,
            translated_params or {},
        )
        response = self.request('GET', self.credit_notes_list_path, params=translated_params or None)
        raw = str(response)[:1200]
        logger.info('factus.credit_note.list response_path=%s raw=%s', self.credit_notes_list_path, raw)
        return response

    def get_credit_note_by_reference_code(self, reference_code: str, *, bill_number: str | None = None) -> dict[str, Any]:
        return self.list_credit_notes(reference_code=reference_code)

    def get_credit_note(self, number: str) -> dict[str, Any]:
        logger.info('factus.credit_note.show request_path=%s number=%s', self.credit_note_show_path, number)
        return self.request('GET', self.credit_note_show_path.format(number=number))


    def get_credit_note_pdf_payload(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.credit_note_download_pdf_path.format(number=number))

    def get_credit_note_xml_payload(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.credit_note_download_xml_path.format(number=number))

    def download_credit_note_pdf(self, number: str) -> bytes:
        payload = self.request('GET', self.credit_note_download_pdf_path.format(number=number))
        content = self._decode_base64_payload(payload, field='pdf_base_64_encoded')
        if content:
            return content
        fallback, _ = self.download_resource(self.credit_note_download_pdf_path.format(number=number))
        return fallback

    def download_credit_note_xml(self, number: str) -> bytes:
        payload = self.request('GET', self.credit_note_download_xml_path.format(number=number))
        content = self._decode_base64_payload(payload, field='xml_base_64_encoded')
        if content:
            return content
        fallback, _ = self.download_resource(self.credit_note_download_xml_path.format(number=number))
        return fallback

    def _decode_base64_payload(self, payload: dict[str, Any], *, field: str) -> bytes:
        data = payload.get('data', payload)
        if not isinstance(data, dict):
            return b''
        encoded = str(data.get(field) or payload.get(field) or '').strip()
        if not encoded:
            return b''
        try:
            return base64.b64decode(encoded, validate=True)
        except Exception:
            logger.warning('No fue posible decodificar base64 field=%s', field)
            return b''

    def get_credit_note_email_content(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.credit_note_email_content_path.format(number=number))

    def send_credit_note_email(
        self,
        number: str,
        payload: dict[str, Any] | None = None,
        *,
        email: str | None = None,
        pdf_base_64_encoded: str | None = None,
    ) -> dict[str, Any]:
        resolved_payload: dict[str, Any] = dict(payload or {})
        if email:
            resolved_payload['email'] = email
        if pdf_base_64_encoded:
            resolved_payload['pdf_base_64_encoded'] = pdf_base_64_encoded
        return self.request('POST', self.credit_note_send_email_path.format(number=number), json=resolved_payload)

    def delete_credit_note(self, reference_code: str) -> dict[str, Any]:
        return self.request('DELETE', self.credit_note_delete_by_reference_path.format(reference_code=reference_code))

    def send_support_document(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not payload.get('provider'):
            raise FactusValidationError('El documento soporte debe incluir provider para enviar a Factus.')
        if not payload.get('items'):
            raise FactusValidationError('El documento soporte no contiene ítems para enviar a Factus.')
        return self.request('POST', self.support_document_validate_path, json=payload)

    def create_and_validate_support_document(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.send_support_document(payload)
        except FactusAPIError as exc:
            detail = (exc.provider_detail or '').lower()
            if exc.status_code == 409 and 'documento soporte por enviar a la dian' in detail:
                raise FactusPendingDianError(
                    'Ya existe un documento soporte pendiente de envío/validación ante DIAN en Factus. '
                    'Debe esperar o sincronizar antes de emitir uno nuevo.',
                    status_code=409,
                    provider_detail=exc.provider_detail,
                    provider_payload=exc.provider_payload,
                ) from exc
            raise

    def list_support_documents(self, **params: Any) -> dict[str, Any]:
        translated_params: dict[str, Any] = {}
        mapping = {
            'number': 'filter[number]',
            'status': 'filter[status]',
            'prefix': 'filter[prefix]',
            'identification': 'filter[identification]',
            'names': 'filter[names]',
            'reference_code': 'filter[reference_code]',
        }
        for key, value in (params or {}).items():
            if value in (None, ''):
                continue
            translated_params[mapping.get(key, key)] = value
        return self.request('GET', self.support_documents_list_path, params=translated_params or None)

    def get_support_document(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.support_document_show_path.format(number=number))


    def get_support_document_pdf_payload(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.support_document_download_pdf_path.format(number=number))

    def get_support_document_xml_payload(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.support_document_download_xml_path.format(number=number))

    def download_support_document_pdf(self, number: str) -> bytes:
        path = self.support_document_download_pdf_path.format(number=number)
        payload = self.request('GET', path)
        content = self._decode_base64_payload(payload, field='pdf_base_64_encoded')
        if content:
            return content
        fallback, _ = self.download_resource(path)
        return fallback

    def download_support_document_xml(self, number: str) -> bytes:
        path = self.support_document_download_xml_path.format(number=number)
        payload = self.request('GET', path)
        content = self._decode_base64_payload(payload, field='xml_base_64_encoded')
        if content:
            return content
        fallback, _ = self.download_resource(path)
        return fallback

    def delete_support_document(self, reference_code: str) -> dict[str, Any]:
        return self.request('DELETE', self.support_document_delete_by_reference_path.format(reference_code=reference_code))


    def send_support_document_adjustment(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not payload.get('reference_support_document_number'):
            raise FactusValidationError(
                'La nota de ajuste debe incluir reference_support_document_number para enviar a Factus.'
            )
        if not payload.get('reference_support_document_cufe'):
            raise FactusValidationError(
                'La nota de ajuste debe incluir reference_support_document_cufe para enviar a Factus.'
            )
        if not payload.get('items'):
            raise FactusValidationError('La nota de ajuste no contiene ítems para enviar a Factus.')
        numbering_range_id = int(payload.get('numbering_range_id') or 0)
        if numbering_range_id <= 0:
            raise FactusValidationError('La nota de ajuste debe incluir numbering_range_id válido para enviar a Factus.')
        logger.info(
            'factus.support_adjustment_note.create request_path=%s reference_support_document_number=%s numbering_range_id=%s',
            self.support_adjustment_note_validate_path,
            payload.get('reference_support_document_number'),
            numbering_range_id,
        )
        return self.request('POST', self.support_adjustment_note_validate_path, json=payload)


    def get_numbering_ranges(self) -> dict[str, Any]:
        """Consulta los rangos de numeración autorizados en Factus."""
        params = {'filter[is_active]': 1}
        logger.info(
            'factus.numbering_ranges.request endpoint=%s method=GET params=%s environment=%s',
            self.numbering_ranges_path,
            params,
            self.environment,
        )
        response = self.request('GET', self.numbering_ranges_path, params=params)
        logger.info(
            'factus.numbering_ranges.response endpoint=%s body_preview=%s',
            self.numbering_ranges_path,
            str(response)[:1200],
        )
        return response

    def get_numbering_range(self, factus_id: int) -> dict[str, Any]:
        return self.request('GET', self.numbering_range_show_path.format(id=factus_id))

    def create_numbering_range(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request('POST', self.numbering_range_create_path, json=payload)

    def delete_numbering_range(self, factus_id: int) -> dict[str, Any]:
        return self.request('DELETE', self.numbering_range_delete_path.format(id=factus_id))

    def update_numbering_range_current(self, *, factus_id: int, current: int) -> dict[str, Any]:
        return self.request(
            'PATCH',
            self.numbering_range_update_path.format(id=factus_id),
            json={'current': current},
        )

    def get_software_numbering_ranges(self) -> dict[str, Any]:
        logger.info(
            'factus.numbering_ranges.software.request endpoint=%s method=GET environment=%s',
            self.numbering_ranges_dian_path,
            self.environment,
        )
        response = self.request('GET', self.numbering_ranges_dian_path)
        logger.info(
            'factus.numbering_ranges.software.response endpoint=%s body_preview=%s',
            self.numbering_ranges_dian_path,
            str(response)[:1200],
        )
        return response

    def health_check(self) -> dict[str, Any]:
        """Smoke test de credenciales/token/acceso a rangos."""
        has_credentials = all(
            [
                bool(str(self.client_id).strip()),
                bool(str(self.client_secret).strip()),
                bool(str(self.username).strip()),
                bool(str(self.password).strip()),
            ]
        )
        result: dict[str, Any] = {
            'environment': self.get_effective_environment(),
            'base_url': self.base_url,
            'numbering_ranges_path': self.numbering_ranges_path,
            'has_credentials': has_credentials,
            'token_ok': False,
            'numbering_ranges_ok': False,
            'ranges_count': 0,
        }
        if not has_credentials:
            return result

        token = self.get_valid_token()
        result['token_ok'] = bool(token)

        payload = self.get_numbering_ranges()
        ranges_data: list[Any] = []
        if isinstance(payload, list):
            ranges_data = payload
        elif isinstance(payload, dict):
            data = payload.get('data', payload)
            if isinstance(data, list):
                ranges_data = data
            elif isinstance(data, dict):
                nested = data.get('data')
                if isinstance(nested, list):
                    ranges_data = nested
                else:
                    maybe_ranges = data.get('numbering_ranges', [])
                    if isinstance(maybe_ranges, list):
                        ranges_data = maybe_ranges
        result['numbering_ranges_ok'] = True
        result['ranges_count'] = len(ranges_data)
        return result

    def get_invoice(self, number: str) -> dict[str, Any]:
        """Consulta una factura electrónica existente en Factus por número."""
        path = self.bill_show_path.format(number=number)
        return self.request(
            'GET',
            path,
            headers={
                'Content-Type': 'application/json',
            },
        )

    def get_invoice_downloads(self, number: str) -> dict[str, Any]:
        """Consulta enlaces de descarga XML/PDF de una factura en Factus."""
        path = self.bill_download_pdf_path.format(number=number)
        return self.request(
            'GET',
            path,
            headers={
                'Content-Type': 'application/json',
            },
        )

    def download_invoice_xml(self, number: str) -> bytes:
        path = self.bill_download_xml_path.format(number=number)
        payload = self.request('GET', path)
        content = self._decode_base64_payload(payload, field='xml_base_64_encoded')
        if content:
            return content
        fallback, _ = self.download_resource(path)
        return fallback

    def download_invoice_pdf(self, number: str) -> bytes:
        path = self.bill_download_pdf_path.format(number=number)
        payload = self.request('GET', path)
        content = self._decode_base64_payload(payload, field='pdf_base_64_encoded')
        if content:
            return content
        fallback, _ = self.download_resource(path)
        return fallback

    def get_invoice_pdf_payload(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.bill_download_pdf_path.format(number=number))

    def get_invoice_xml_payload(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.bill_download_xml_path.format(number=number))

    def get_bill_pdf(self, number: str) -> dict[str, Any]:
        return self.get_invoice_pdf_payload(number)

    def get_bill_xml(self, number: str) -> dict[str, Any]:
        return self.get_invoice_xml_payload(number)

    def list_invoices(self, **params: Any) -> dict[str, Any]:
        mapping = {
            'reference_code': 'filter[reference_code]',
            'number': 'filter[number]',
            'status': 'filter[status]',
            'prefix': 'filter[prefix]',
            'identification': 'filter[identification]',
            'names': 'filter[names]',
        }
        query_params: dict[str, Any] = {}
        for key, value in params.items():
            if value in (None, ''):
                continue
            query_key = mapping.get(key, key)
            query_params[query_key] = value
        return self.request('GET', self.bills_list_path, params=query_params)

    def get_invoice_by_reference_code(self, reference_code: str) -> dict[str, Any]:
        return self.list_invoices(reference_code=reference_code)

    def get_invoice_email_content(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.bill_email_content_path.format(number=number))

    def get_bill_email_content(self, number: str) -> dict[str, Any]:
        return self.get_invoice_email_content(number)

    def delete_invoice(self, reference_code: str) -> dict[str, Any]:
        return self.request('DELETE', self.bill_delete_by_reference_path.format(reference_code=reference_code))

    def get_invoice_events(self, number: str) -> dict[str, Any]:
        return self.request('GET', self.bill_events_path.format(number=number))

    def tacit_acceptance(self, number: str) -> dict[str, Any]:
        return self.request('POST', self.bill_tacit_acceptance_path.format(number=number), json={})

    def send_invoice_email(
        self,
        number: str,
        email: str | None = None,
        *,
        pdf_base_64_encoded: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if email:
            payload['email'] = email
        if pdf_base_64_encoded:
            payload['pdf_base_64_encoded'] = pdf_base_64_encoded
        return self.request('POST', self.bill_send_email_path.format(number=number), json=payload)

    def send_bill_email(
        self,
        number: str,
        email: str,
        pdf_base_64_encoded: str | None = None,
    ) -> dict[str, Any]:
        return self.send_invoice_email(number, email=email, pdf_base_64_encoded=pdf_base_64_encoded)

    def get_invoice_email_template(self, number: str) -> dict[str, Any]:
        """Alias legacy: usar get_invoice_email_content."""
        return self.get_invoice_email_content(number)

    def upload_custom_pdf(self, number: str, pdf_bytes: bytes, filename: str | None = None) -> dict[str, Any]:
        token = self.get_valid_token()
        url = f"{self.base_url}{self.bill_custom_pdf_upload_path.format(number=number)}"
        files = {
            'file': (filename or f'{number}.pdf', pdf_bytes, 'application/pdf'),
        }
        headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
        try:
            response = requests.post(url, headers=headers, files=files, timeout=45)
            if response.status_code == 401:
                token = self.authenticate().access_token
                headers['Authorization'] = f'Bearer {token}'
                response = requests.post(url, headers=headers, files=files, timeout=45)
            response.raise_for_status()
            return response.json()
        except requests.HTTPError as exc:
            detail = (exc.response.text or '')[:500] if exc.response is not None else ''
            raise FactusAPIError(
                f'Factus rechazó el PDF personalizado. Detalle: {detail}' if detail else 'Factus rechazó el PDF personalizado.',
                status_code=getattr(exc.response, 'status_code', None),
                provider_detail=detail,
            ) from exc
        except requests.RequestException as exc:
            raise FactusAPIError('No fue posible subir PDF personalizado a Factus.') from exc
