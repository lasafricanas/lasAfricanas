# Diagrama UML del sistema Las Africanas

Este documento resume la composicion actual del sistema segun el codigo fuente del proyecto.
Los diagramas estan escritos en Mermaid para que puedan editarse o renderizarse en Markdown compatible.

## 1. Diagrama de componentes

```mermaid
flowchart LR
    subgraph Cliente["Cliente / Navegador"]
        UI["Frontend React + Vite"]
        Pages["Paginas: Dashboard, Ventas, Caja, Taller, Articulos, Facturacion"]
        Stores["Stores y Contextos: authStore, carritoStore, AuthContext, NotificationContext"]
        ApiClient["Cliente API Axios/fetch"]
        UI --> Pages
        Pages --> Stores
        Pages --> ApiClient
    end

    subgraph Backend["Backend Django + DRF"]
        Router["Router API /api/"]
        Auth["Autenticacion JWT y sesiones"]
        Core["apps.core: configuracion, impuestos, auditoria"]
        Usuarios["apps.usuarios: usuarios y perfiles"]
        Inventario["apps.inventario: productos, categorias, proveedores, movimientos"]
        Ventas["apps.ventas: clientes, ventas, caja, descuentos"]
        Taller["apps.taller: motos, mecanicos, ordenes"]
        Facturacion["apps.facturacion: facturas electronicas, notas credito, documentos soporte, rangos"]
        IntegracionFactus["apps.facturacion_electronica: cliente Factus, tokens, catalogos, homologaciones"]
        Services["Servicios de negocio: calculo venta, cierre caja, emision documentos, sincronizacion"]

        Router --> Auth
        Router --> Core
        Router --> Usuarios
        Router --> Inventario
        Router --> Ventas
        Router --> Taller
        Router --> Facturacion
        Ventas --> Services
        Facturacion --> Services
        Services --> IntegracionFactus
    end

    subgraph Datos["Persistencia y archivos"]
        DB[("PostgreSQL")]
        Media[("Media local: logos, XML, PDF, QR")]
        Legacy["Archivos XLSX legacy /data"]
    end

    subgraph Externos["Servicios externos"]
        Factus["API Factus"]
        DIAN["DIAN"]
    end

    ApiClient -->|"HTTP JSON /api"| Router
    Router --> DB
    Services --> DB
    Core --> Media
    Facturacion --> Media
    Legacy -->|"scripts import_legacy_*"| DB
    IntegracionFactus -->|"OAuth + documentos electronicos"| Factus
    Factus --> DIAN
```

## 2. Diagrama de clases principales

```mermaid
classDiagram
    direction LR

    class BaseModel {
        +DateTime created_at
        +DateTime updated_at
        +Boolean is_active
        +soft_delete()
        +restore()
    }

    class Usuario {
        +String username
        +String tipo_usuario
        +Boolean es_cajero
        +String telefono
        +String sede
        +JSON modulos_permitidos
    }

    class PerfilVendedor {
        +Decimal descuento_maximo
        +Boolean puede_eliminar_ventas
        +Boolean puede_ver_costo
        +Boolean puede_modificar_precios
        +Decimal comision_porcentaje
        +Decimal meta_mensual
        +puede_aplicar_descuento()
    }

    class Cliente {
        +String tipo_documento
        +String numero_documento
        +String nombre
        +String telefono
        +String email
    }

    class Categoria {
        +String nombre
        +String descripcion
        +Integer orden
    }

    class Proveedor {
        +String nombre
        +String nit
        +String telefono
        +String email
    }

    class Producto {
        +String codigo
        +String nombre
        +Decimal precio_costo
        +Decimal precio_venta
        +Decimal stock
        +Decimal iva_porcentaje
        +Boolean es_servicio
        +stock_bajo
        +margen_utilidad
    }

    class MovimientoInventario {
        +String tipo
        +Decimal cantidad
        +Decimal stock_anterior
        +Decimal stock_nuevo
        +Decimal costo_unitario
        +String referencia
    }

    class ProductoFavorito {
        +String alias
        +Integer orden
    }

    class Venta {
        +String tipo_comprobante
        +String numero_comprobante
        +DateTime fecha
        +Decimal subtotal
        +Decimal descuento_porcentaje
        +Decimal iva
        +Decimal total
        +String medio_pago
        +String estado
        +Boolean inventario_ya_afectado
        +afecta_inventario
        +requiere_envio_dian
        +convertir_a_factura()
    }

    class DetalleVenta {
        +Decimal cantidad
        +Decimal precio_unitario
        +Decimal descuento_unitario
        +Decimal iva_porcentaje
        +Decimal subtotal
        +Decimal total
        +Boolean afecto_inventario
    }

    class SolicitudDescuento {
        +Decimal descuento_solicitado
        +Decimal descuento_aprobado
        +String estado
    }

    class VentaAnulada {
        +String motivo
        +String descripcion
        +Boolean devuelve_inventario
    }

    class Mecanico {
        +String nombre
        +String telefono
        +String email
    }

    class Moto {
        +String placa
        +String marca
        +String modelo
        +String color
        +Date fecha_ingreso
    }

    class OrdenTaller {
        +String estado
        +String observaciones
        +DateTime fecha_entrega
        +total_repuestos
    }

    class OrdenRepuesto {
        +Decimal cantidad
        +Decimal precio_unitario
        +Decimal subtotal
    }

    class FacturaElectronica {
        +String cufe
        +String uuid
        +String number
        +String estado_electronico
        +String xml_url
        +String pdf_url
        +Boolean emitida_en_factus
        +String estado_acreditacion
    }

    class NotaCreditoElectronica {
        +String number
        +String tipo_nota
        +String estado_local
        +String estado_electronico
        +String cufe
        +String uuid
    }

    class NotaCreditoDetalle {
        +Decimal cantidad_original_facturada
        +Decimal cantidad_ya_acreditada
        +Decimal cantidad_a_acreditar
        +Decimal total_linea
        +Boolean afecta_inventario
    }

    class DocumentoSoporteElectronico {
        +String number
        +String proveedor_nombre
        +String proveedor_documento
        +String status
        +String cufe
        +String uuid
    }

    class NotaAjusteDocumentoSoporte {
        +String number
        +String uuid
        +String cufe
        +String status
    }

    class RangoNumeracionDIAN {
        +Integer factus_range_id
        +String environment
        +String document_code
        +String prefijo
        +Integer desde
        +Integer hasta
        +Boolean is_selected_local
    }

    class ConfiguracionDIAN {
        +String nit_empresa
        +String software_id
        +String software_pin
        +String prefijo_facturacion
    }

    class RemisionNumeracion {
        +String prefix
        +Integer current
        +Integer range_from
        +Integer range_to
    }

    class RemisionNumeracionHistorial {
        +JSON previous_data
        +JSON new_data
        +DateTime changed_at
    }

    class Auditoria {
        +DateTime fecha_hora
        +String usuario_nombre
        +String accion
        +String modelo
        +String objeto_id
    }

    BaseModel <|-- PerfilVendedor
    BaseModel <|-- Cliente
    BaseModel <|-- Categoria
    BaseModel <|-- Proveedor
    BaseModel <|-- Producto
    BaseModel <|-- MovimientoInventario
    BaseModel <|-- ProductoFavorito
    BaseModel <|-- Venta
    BaseModel <|-- DetalleVenta
    BaseModel <|-- SolicitudDescuento
    BaseModel <|-- VentaAnulada
    BaseModel <|-- Mecanico
    BaseModel <|-- Moto
    BaseModel <|-- OrdenTaller
    BaseModel <|-- OrdenRepuesto

    Usuario "1" -- "0..1" PerfilVendedor
    Usuario "1" -- "0..*" Venta : vendedor/creador/cajero
    Usuario "1" -- "0..*" MovimientoInventario
    Usuario "1" -- "0..*" ProductoFavorito
    Usuario "1" -- "0..*" SolicitudDescuento : vendedor/aprobador
    Usuario "1" -- "0..*" Auditoria

    Categoria "1" -- "0..*" Producto
    Proveedor "0..1" -- "0..*" Producto
    Producto "1" -- "0..*" MovimientoInventario
    Producto "1" -- "0..*" ProductoFavorito

    Cliente "1" -- "0..*" Venta
    Venta "1" -- "1..*" DetalleVenta
    Producto "1" -- "0..*" DetalleVenta
    Venta "0..1" -- "0..*" Venta : remision_origen
    Venta "1" -- "0..1" VentaAnulada

    Cliente "0..1" -- "0..*" Moto
    Proveedor "0..1" -- "0..*" Moto
    Mecanico "1" -- "0..*" Moto
    Moto "1" -- "0..*" OrdenTaller
    Mecanico "1" -- "0..*" OrdenTaller
    OrdenTaller "1" -- "0..*" OrdenRepuesto
    Producto "1" -- "0..*" OrdenRepuesto
    Venta "0..1" -- "0..*" OrdenTaller

    Venta "1" -- "0..1" FacturaElectronica
    FacturaElectronica "1" -- "0..*" NotaCreditoElectronica
    Venta "0..1" -- "0..*" NotaCreditoElectronica : venta_origen
    NotaCreditoElectronica "1" -- "0..*" NotaCreditoDetalle
    DetalleVenta "1" -- "0..*" NotaCreditoDetalle
    Producto "1" -- "0..*" NotaCreditoDetalle
    DocumentoSoporteElectronico "1" -- "0..*" NotaAjusteDocumentoSoporte
    RangoNumeracionDIAN "1" -- "0..*" ConfiguracionDIAN
    RemisionNumeracion "1" -- "0..*" RemisionNumeracionHistorial
```

## 3. Flujo principal de venta y caja

```mermaid
sequenceDiagram
    actor Vendedor
    participant Frontend as React - Ventas
    participant API as Django REST API
    participant Ventas as apps.ventas
    participant Inventario as apps.inventario
    participant Caja as CajaViewSet
    participant Facturacion as apps.facturacion
    participant Factus as API Factus
    participant DB as PostgreSQL

    Vendedor->>Frontend: Crea venta o remision
    Frontend->>API: POST /api/ventas/
    API->>Ventas: Valida cliente, vendedor, descuentos y totales
    Ventas->>DB: Guarda Venta y DetalleVenta

    alt Venta tipo FACTURA en borrador
        Vendedor->>Frontend: Envia venta a caja
        Frontend->>API: POST /api/ventas/{id}/enviar-a-caja/
        API->>Ventas: Cambia estado a ENVIADA_A_CAJA
        Ventas->>DB: Actualiza venta
    end

    actor Cajero
    Cajero->>Frontend: Factura venta pendiente
    Frontend->>API: POST /api/caja/{id}/facturar/
    API->>Caja: Valida permisos, stock y pago
    Caja->>Inventario: Genera salidas de inventario
    Inventario->>DB: Actualiza stock y MovimientoInventario
    Caja->>Ventas: Cierra venta como COBRADA
    Ventas->>DB: Actualiza estado y datos de pago

    opt Factura electronica
        API->>Facturacion: Emitir factura completa
        Facturacion->>Factus: Enviar payload electronico
        Factus-->>Facturacion: CUFE, numero, PDF/XML, estado DIAN
        Facturacion->>DB: Guarda FacturaElectronica
    end
```

## 4. Flujo de taller

```mermaid
sequenceDiagram
    actor Usuario
    participant Frontend as React - Taller
    participant API as Django REST API
    participant Taller as apps.taller
    participant Inventario as apps.inventario
    participant Ventas as apps.ventas
    participant DB as PostgreSQL

    Usuario->>Frontend: Registra moto y orden de taller
    Frontend->>API: POST /api/motos/ y /api/ordenes-taller/
    API->>Taller: Crea Moto, OrdenTaller y repuestos
    Taller->>DB: Guarda orden y OrdenRepuesto

    Usuario->>Frontend: Marca orden lista para facturar
    Frontend->>API: PATCH /api/ordenes-taller/{id}/
    API->>Taller: Cambia estado a LISTO_FACTURAR
    Taller->>Inventario: Reserva o descuenta repuestos segun flujo
    Inventario->>DB: Actualiza productos/movimientos

    Usuario->>Frontend: Genera venta asociada
    Frontend->>API: Accion de facturacion de orden
    API->>Ventas: Crea Venta con DetalleVenta
    Ventas->>DB: Asocia OrdenTaller.venta
```

## 5. Flujo de nota credito

```mermaid
sequenceDiagram
    actor Usuario
    participant Frontend as React - Notas credito
    participant API as Django REST API
    participant Facturacion as apps.facturacion
    participant Factus as API Factus
    participant DB as PostgreSQL

    Usuario->>Frontend: Solicita nota credito parcial o total
    Frontend->>API: POST /api/facturacion/facturas/{id}/notas-credito/preview/
    API->>Facturacion: Calcula lineas acreditables
    Facturacion-->>Frontend: Preview con saldos y totales

    Usuario->>Frontend: Confirma emision
    Frontend->>API: POST parcial o total
    API->>Facturacion: Crea NotaCreditoElectronica y NotaCreditoDetalle
    Facturacion->>Factus: Envia nota credito
    Factus-->>Facturacion: Estado, CUFE, PDF/XML
    Facturacion->>DB: Actualiza nota y factura origen
```

## 6. Modulos principales del frontend

```mermaid
flowchart TB
    App["App.tsx"]
    Layout["Layout"]
    Auth["AuthContext / authStore"]
    Notifications["NotificationContext"]
    Api["src/api/*"]

    App --> Auth
    App --> Notifications
    App --> Layout
    Layout --> Dashboard["Dashboard"]
    Layout --> Configuracion["Configuracion"]
    Layout --> Articulos["Articulos"]
    Layout --> Taller["Taller"]
    Layout --> Ventas["Ventas"]
    Layout --> Caja["Caja"]
    Layout --> Remisiones["Remisiones"]
    Layout --> Facturas["Facturas"]
    Layout --> NotasCredito["NotasCreditoPage / Crear / Detalle"]
    Layout --> DocumentosSoporte["DocumentosSoportePage / Crear"]

    Dashboard --> Api
    Articulos --> Api
    Taller --> Api
    Ventas --> Api
    Caja --> Api
    Facturas --> Api
    NotasCredito --> Api
    DocumentosSoporte --> Api

    Api --> Backend["Backend /api"]
```

## 7. Resumen por modulo

| Modulo | Responsabilidad principal |
| --- | --- |
| `frontend` | Interfaz de usuario React, rutas, formularios, tablas y consumo de API. |
| `apps.usuarios` | Usuario personalizado, roles, permisos de cajero/vendedor y acceso a modulos. |
| `apps.core` | Configuracion de empresa, configuracion de facturacion, impuestos y auditoria. |
| `apps.inventario` | Productos, categorias, proveedores, favoritos y movimientos de stock. |
| `apps.ventas` | Clientes, ventas, remisiones, cotizaciones, caja, descuentos y anulaciones. |
| `apps.taller` | Motos, mecanicos, ordenes de taller y repuestos usados en servicio. |
| `apps.facturacion` | Factura electronica, notas credito, documentos soporte, numeracion DIAN/Factus y remisiones. |
| `apps.facturacion_electronica` | Infraestructura de integracion con Factus: tokens, cliente API, catalogos y homologaciones. |
| `data` y `scripts` | Importacion y migracion de datos legacy desde archivos XLSX. |
