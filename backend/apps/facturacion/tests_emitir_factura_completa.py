from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.facturacion.services.emitir_factura_completa import emitir_factura_completa


class EmitirFacturaCompletaFlowTests(SimpleTestCase):
    @patch('apps.facturacion.services.emitir_factura_completa.facturar_venta')
    def test_default_flow_returns_immediately_without_assets(self, mocked_facturar_venta):
        factura = SimpleNamespace(number='FAC-1', estado_electronico='ACEPTADA')
        mocked_facturar_venta.return_value = factura

        result = emitir_factura_completa(venta_id=1)

        mocked_facturar_venta.assert_called_once_with(1, triggered_by=None, fast_mode=True)
        self.assertIs(result['factura'], factura)
        self.assertEqual(result['warnings'], [])

    @patch('apps.facturacion.services.emitir_factura_completa.facturar_venta')
    def test_include_assets_true_keeps_compatible_return_shape(self, mocked_facturar_venta):
        factura = SimpleNamespace(number='FAC-1', estado_electronico='ACEPTADA')
        mocked_facturar_venta.return_value = factura

        result = emitir_factura_completa(venta_id=1, include_assets=True)

        self.assertIs(result['factura'], factura)
        self.assertEqual(result['warnings'], [])
