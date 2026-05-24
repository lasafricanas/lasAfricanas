from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from apps.facturacion.services.emitir_factura_completa import emitir_factura_completa


class EmitirFacturaCompletaFlowTests(SimpleTestCase):
    @patch('apps.facturacion.services.emitir_factura_completa.send_invoice_email_via_factus')
    @patch('apps.facturacion.services.emitir_factura_completa.upload_custom_pdf_to_factus')
    @patch('apps.facturacion.services.emitir_factura_completa.download_xml')
    @patch('apps.facturacion.services.emitir_factura_completa.FactusClient')
    @patch('apps.facturacion.services.emitir_factura_completa.facturar_venta')
    def test_pending_retry_without_number_returns_warning_and_skips_remote_steps(
        self,
        mocked_facturar_venta,
        mocked_client_cls,
        mocked_download_xml,
        mocked_upload_pdf,
        mocked_send_email,
    ):
        factura = SimpleNamespace(number='', estado_electronico='PENDIENTE_REINTENTO')
        mocked_facturar_venta.return_value = factura

        result = emitir_factura_completa(venta_id=1)

        self.assertIs(result['factura'], factura)
        self.assertEqual(
            result['warnings'],
            [
                {
                    'component': 'dian',
                    'message': 'La factura fue recibida por Factus y está pendiente de envío/validación en DIAN. Aún no tiene número oficial, CUFE, XML ni PDF.',
                }
            ],
        )
        mocked_client_cls.return_value.get_invoice.assert_not_called()
        mocked_download_xml.assert_not_called()
        mocked_upload_pdf.assert_not_called()
        mocked_send_email.assert_not_called()

    @patch('apps.facturacion.services.emitir_factura_completa.send_invoice_email_via_factus', return_value=True)
    @patch('apps.facturacion.services.emitir_factura_completa.upload_custom_pdf_to_factus', return_value=True)
    @patch('apps.facturacion.services.emitir_factura_completa.download_xml')
    @patch('apps.facturacion.services.emitir_factura_completa.FactusClient')
    @patch('apps.facturacion.services.emitir_factura_completa.facturar_venta')
    def test_accepted_with_number_runs_sync_xml_pdf_and_email(
        self,
        mocked_facturar_venta,
        mocked_client_cls,
        mocked_download_xml,
        _mocked_upload_pdf,
        _mocked_send_email,
    ):
        factura = Mock()
        factura.number = 'FAC-123'
        factura.estado_electronico = 'ACEPTADA'
        factura.public_url = ''
        factura.qr_data = ''
        factura.qr_image_url = ''
        factura.qr_image_data = ''
        factura.xml_url = 'https://factus.example/xml/FAC-123.xml'

        mocked_facturar_venta.return_value = factura
        mocked_client = mocked_client_cls.return_value
        mocked_client.get_invoice.return_value = {
            'data': {
                'bill': {
                    'public_url': 'https://factus.example/public/FAC-123',
                    'qr': 'qr-payload',
                    'qr_image': 'https://factus.example/qr/FAC-123.png',
                }
            }
        }

        result = emitir_factura_completa(venta_id=1)

        self.assertIs(result['factura'], factura)
        self.assertEqual(result['warnings'], [])
        mocked_client.get_invoice.assert_called_once_with('FAC-123')
        mocked_download_xml.assert_called_once_with(factura)
