"""Orquestador de flujo completo de facturación electrónica con Factus."""

from __future__ import annotations

import logging
from typing import Any

from apps.facturacion.models import FacturaElectronica
from apps.facturacion.services.facturar_venta import facturar_venta
from apps.usuarios.models import Usuario

logger = logging.getLogger(__name__)


def _has_official_factus_number(factura: FacturaElectronica) -> bool:
    return bool(str(factura.number or '').strip())


def emitir_factura_completa(
    venta_id: int,
    triggered_by: Usuario | None = None,
    *,
    include_assets: bool = False,
) -> dict[str, Any]:
    factura = facturar_venta(venta_id, triggered_by=triggered_by, fast_mode=True)
    warnings: list[dict[str, str]] = []

    estado_electronico = factura.estado_electronico
    if estado_electronico == 'PENDIENTE_REINTENTO' and not _has_official_factus_number(factura):
        warnings.append({
            'component': 'dian',
            'message': 'La factura fue recibida por Factus y está pendiente de envío/validación en DIAN. Aún no tiene número oficial, CUFE, XML ni PDF.'
        })
        return {'factura': factura, 'warnings': warnings}

    if estado_electronico not in {'ACEPTADA', 'ACEPTADA_CON_OBSERVACIONES', 'PENDIENTE_REINTENTO'}:
        return {'factura': factura, 'warnings': warnings}

    if not include_assets:
        return {'factura': factura, 'warnings': warnings}

    return {'factura': factura, 'warnings': warnings}
