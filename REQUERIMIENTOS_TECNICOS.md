# Hoja de Requerimientos Técnicos — Gestión Digital de Conformidades (KIZUNA · WhatsApp · Landing)

| Campo | Valor |
|---|---|
| Cliente | Yamaha – Perú |
| Proveedor / Responsable técnico | Cristian Fernando Chávez Torres |
| Versión del documento | 1.14 — 22/12/2026 (1.13 + landing (M6): título "¡Bienvenido a Yamaha!" sobre el formulario y check 1 obligatorio, ENVIAR solo se habilita con él marcado; la API no cambia) · 1.13 — 03/12/2026 (1.12 + landing (M6): el header muestra el logo oficial de Yamaha que entregó el responsable en lugar del texto "YAMAHA"; la API no cambia) · 1.12 — 30/11/2026 (1.11 + landing (M6): el check 2 solo se puede marcar con el check 1 marcado; sin él queda desmarcado y deshabilitado; la API no cambia) · 1.11 — 29/11/2026 (1.10 + RN-04: cada solicitud de KIZUNA sigue el flujo completo. Un `IdentifierId` nuevo crea registro, enlace y WhatsApp aunque el cliente + Dealer tenga otros registros (sin copias vinculadas ni índice único de cliente + Dealer); el reenvío del mismo `IdentifierId` envía un WhatsApp con un enlace nuevo, también si fue rechazado (sin `409`), y la nueva respuesta reemplaza a la anterior; migración `c3d8e1f0a9b2`) · 1.10 — 29/11/2026 (1.9 + la landing (M6) muestra solo dos checks con textos nuevos; solo el check 1 enlaza el "aviso de privacidad" (en negrita) y el check 3, del Dealer, se oculta y se envía siempre `false`; la intro dice "aviso de privacidad") · 1.9 — 29/11/2026 (1.8 + el pop-up de privacidad de la landing (M6) muestra el aviso de privacidad "Ficha de clientes" que entregó el responsable en Word, en lugar de la copia de la página oficial; `PRIVACY_POLICY_VERSION` pasa a `v2`) · 1.8 — 21/11/2026 (1.7 + la salida hacia KIZUNA (callback de M5) sigue la documentación de KIZUNA: Token API propio con password grant y Consent Response API, especificados en `INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md`; cambian el payload del callback (`identifierId`, `marketingConsentDealer`), la respuesta esperada y el mock; `POST /api/v1/consents` acepta también `identifierId`; PENDIENTE-13 resuelto) · 1.7 — 19/11/2026 (1.6 + la entrada de KIZUNA pasa de Apigee a Cloud Run IAM, especificada en `INTEGRACION_KIZUNA_CLOUD_RUN_IAM.spec.md`; solo referencias) · 1.6 — 18/11/2026 (1.5 + autenticación OAuth 2.0 con KIZUNA en ambos sentidos, especificada en `INTEGRACION_KIZUNA_OAUTH2.spec.md`; incorpora las decisiones de la sección 11) |
| Nube | Google Cloud (proyecto provisto por Yamaha). **Base de datos, backend y landing se despliegan en Google Cloud** |
| Stack | Python + FastAPI · PostgreSQL (Cloud SQL) · Astro · Twilio WhatsApp |
| Ambiente | Solo Producción (desarrollo y pruebas en local) |

---

## 0. Cómo usar este documento (instrucciones para agentes de IA)

Este documento es la **fuente de verdad** para construir la solución. Si trabajas con un asistente de código (Claude Code, Gemini, etc.):

1. Construye **un módulo a la vez** siguiendo el orden de la sección 3 (de la capa más baja a la más alta). No avances al siguiente módulo sin cumplir los **criterios de aceptación** del actual.
2. **No inventes reglas de negocio.** Todo lo marcado como `⚠️ PENDIENTE-n` está abierto: implementa solo lo indicado como "mientras tanto" y deja un `TODO(PENDIENTE-n)` en el código.
3. Todo valor marcado como **configurable** se lee de variables de entorno (sección 9). Nunca lo escribas fijo en el código.
4. Lo marcado como **(propuesta)** es una recomendación técnica que el responsable aprobó como punto de partida; puede cambiar.
5. Convención: **código, nombres de tablas y campos en inglés**; **textos visibles al usuario en español**.
6. **Nunca** escribas datos personales (identificador del cliente, nombre, teléfono, correo, IP) en logs sin enmascarar.

---

## 1. Contexto y alcance

Plataforma para gestionar digitalmente las conformidades de tratamiento de datos personales de los clientes finales de Yamaha:

1. **KIZUNA** (operado al 100% por Yamaha, fuera de alcance) envía los datos del cliente al **Backend**.
2. El Backend registra el cliente en la **Base de Datos** y envía un **WhatsApp** (Twilio) con un enlace único.
3. El cliente abre la **Landing**, marca o desmarca sus autorizaciones y envía (desde la v1.10 se muestran 2; la del Dealer se envía siempre `false`).
4. El Backend registra las respuestas y **notifica a KIZUNA** (con reintentos). KIZUNA también puede **consultar** los estados a demanda.

### 1.1 Dentro del alcance

- Base de datos (Cloud SQL – PostgreSQL).
- Backend API (FastAPI): recepción desde KIZUNA, consulta, notificación a KIZUNA, API pública para la landing y webhook de Twilio.
- Integración con Twilio WhatsApp (número nuevo y exclusivo, plantilla, envío y registro de estados y errores).
- Landing de conformidad, página de agradecimiento y página de enlace inválido o vencido (Astro).
- Aprovisionamiento en Google Cloud y **despliegue manual** en Producción.

### 1.2 Fuera del alcance

- Cualquier configuración o desarrollo dentro de KIZUNA, incluida la RN-02 (validación de conformidad vigente) y el envío a D365.
- Reintentos o reenvíos del WhatsApp cuando el cliente no abre el enlace.
- Paneles de administración, reportes o formularios adicionales.
  > **Nota (15/11/2026):** Los paneles de administración del BackOffice se especifican en `BACKOFFICE_DEALERS.spec.md`.
  > **Nota (18/11/2026, actualizada el 19/11/2026):** La autenticación entre KIZUNA y la API se especifica en dos documentos: la **entrada** (KIZUNA → API) con Cloud Run IAM + cuenta de servicio en `INTEGRACION_KIZUNA_CLOUD_RUN_IAM.spec.md` (reemplaza a Apigee, descartado por costo), y la **salida** (callback, Entra ID de KIZUNA) en `INTEGRACION_KIZUNA_OAUTH2.spec.md`.
- **CI/CD automatizado** (solo despliegue manual).
- Ambientes de QA o Desarrollo en la nube.

### 1.3 Reglas de negocio aplicables (ajustadas)

| ID | Regla | Dónde se implementa |
|---|---|---|
| RN-01 | **Desde la v1.14 la landing exige el check 1:** ENVIAR está deshabilitado sin él, así que un cliente ya no puede registrar su rechazo desde la landing (si no acepta, no envía y el registro queda `PENDIENTE`). La API no cambia y sigue aplicando esta regla a cualquier envío sin el check 1. Si el check 1 (Tratamiento de Datos Personales) queda desmarcado, el estado final es **NO ACEPTADO**: se aplica **borrado lógico** (`is_deleted = 1`), se **anula el nombre del cliente** (el teléfono se conserva por trazabilidad) y no se conservan las respuestas de marketing. Se notifica a KIZUNA. | Backend (M4, M5) · Landing (M6) |
| RN-02 | Conformidad vigente para el mismo Dealer. | **KIZUNA — no aplica a este desarrollo** |
| RN-03 | La conformidad está asociada al Dealer. Un mismo cliente (`customerId`) con **otro Dealer** (`dealerCode`) genera un registro nuevo, un WhatsApp nuevo y un enlace nuevo. | Backend (M2) |
| RN-04 | **Cada solicitud de KIZUNA sigue el flujo completo** (v1.11, decisión del responsable del 29/11/2026: el servicio lo consume KIZUNA y, si reenvía, el cliente debe volver a recibir el mensaje). Un `IdentifierId` **nuevo** crea un registro, un enlace y un WhatsApp aunque el cliente ya tenga registros (activos, respondidos o rechazados) con el mismo Dealer; los anteriores no se tocan y sus enlaces siguen vigentes. Un **reenvío del mismo `IdentifierId`** actualiza los datos del cliente (nombre, teléfono, correo, nombre del Dealer, información adicional) y envía un **WhatsApp con un enlace nuevo**: si el registro estaba `ACEPTADO` conserva su respuesta hasta la nueva; si estaba `NO_ACEPTADO` se reactiva como `PENDIENTE`. Al responder con un enlace, los demás enlaces sin usar de esa transacción quedan usados; la nueva respuesta reemplaza a la anterior y KIZUNA recibe otro callback con el mismo `IdentifierId`. Hasta la v1.10 un ID nuevo con un registro activo se guardaba como copia vinculada, sin WhatsApp, y el reenvío del mismo ID no enviaba WhatsApp (`409` si estaba rechazado). | Backend (M2, M4, M5) |
| RN-05 | **Nueva compra tras un rechazo:** con un `IdentifierId` nuevo se crea un **registro nuevo** y se envía un **nuevo WhatsApp** para que el cliente pueda aceptar (desde la v1.11 es un caso más de RN-04: no depende de los registros anteriores). Por eso el cliente + Dealer **no es único**: la **PK es el ID de transacción**. | Backend (M2) |

### 1.4 Diagramas y mockups de referencia

- Flujo original (referencial; el carril KIZUNA cambió según la sección 1): `./assets/flujo-proceso-original.png`
- Mockup de la landing: `./assets/mockup-landing.png`
- Mockup del WhatsApp: `./assets/mockup-whatsapp.png`

---

## 2. Arquitectura

```
                     ┌────────────────────────── Google Cloud (proyecto Yamaha) ───────────────────────────┐
                     │                                                                                     │
 KIZUNA ──POST /api/v1/consents──►┌──────────────────────┐      ┌──────────────────────────┐              │
 (Yamaha) ◄──callback (3 reint.)──│ Backend FastAPI      │◄────►│ Cloud SQL (PostgreSQL)   │              │
 KIZUNA ──GET /api/v1/consents ──►│ Cloud Run            │      └──────────────────────────┘              │
                     │            │                      │──secrets──► Secret Manager                      │
                     │            └───┬──────────▲───────┘                                                 │
                     │                │ envío    │ status callback                                         │
                     │                ▼          │                                                         │
                     │            Twilio WhatsApp API ───► Cliente (WhatsApp, Android/iOS)                 │
                     │                                         │ abre enlace (?t=token)                    │
                     │            ┌──────────────────────┐     ▼                                           │
                     │            │ Landing Astro (static)│◄── Navegador ──► /api/v1/public/... (Backend)  │
                     │            │ Firebase Hosting      │                                                │
                     │            └──────────────────────┘                                                 │
                     └─────────────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 Tecnologías por componente

| Capa | Tecnología | Notas |
|---|---|---|
| Base de datos | **PostgreSQL 16** gestionado en **Cloud SQL** | Región: ⚠️ PENDIENTE-09 (la define Yamaha) |
| Migraciones | **Alembic** | Se ejecutan manualmente vía Cloud SQL Auth Proxy |
| Backend | **Python 3.12+**, **FastAPI**, **Uvicorn** | Async de punta a punta |
| ORM / acceso a datos | **SQLAlchemy 2.x (async)** + **asyncpg** | |
| Validación / config | **Pydantic v2** + **pydantic-settings** | Toda la configuración por variables de entorno |
| HTTP saliente (KIZUNA) | **httpx** (async) | Reintentos con backoff configurable |
| Twilio | **twilio** (SDK oficial de Python) + **Content API** (plantillas) | Validación de firma con `RequestValidator` |
| Gestión de dependencias | **uv** (propuesta) | `pyproject.toml` |
| Calidad | **ruff** (lint + format), **pytest**, **pytest-asyncio** | |
| Contenedor | Docker (`python:3.12-slim`) | |
| Cómputo backend | **Cloud Run** | `min-instances=1`, CPU siempre asignada (ver M7) |
| Secretos | **Secret Manager** | Montados en Cloud Run como variables de entorno |
| Imágenes | **Artifact Registry** | |
| Frontend | **Astro** (salida estática, `output: 'static'`), **TypeScript** | Sin frameworks de UI; JS mínimo |
| Estilos | **Tailwind CSS** (propuesta) o CSS plano | Colores corporativos de Yamaha (azul y blanco) según el mockup |
| Hosting landing | **Firebase Hosting** (en el mismo proyecto de Google Cloud) | Dominio propio con DNS en Hostinger y SSL automático |
| Logs | **Cloud Logging** (logs JSON a stdout) | Enmascarar datos personales |
| Desarrollo local | **docker compose** (PostgreSQL) + **ngrok** (webhook Twilio) + Postman | |

### 2.2 Repositorios (los crea el responsable)

| Repositorio (nombre propuesto) | Contenido |
|---|---|
| `yamaha-consent-api` | Backend FastAPI, migraciones Alembic, Dockerfile, docker compose local |
| `yamaha-consent-landing` | Proyecto Astro (landing, página de agradecimiento y página de enlace inválido) |

---

## 3. Orden de construcción (módulos)

| # | Módulo | Capa | Depende de |
|---|---|---|---|
| M0 | Base del proyecto y entorno local | Transversal | — |
| M1 | Base de datos: modelo y migraciones | Datos | M0 |
| M2 | Backend core: configuración, seguridad, normalización, API para KIZUNA (recepción y consulta) | Backend | M1 |
| M3 | Integración con Twilio WhatsApp (envío y webhook de estados) | Backend / Integración | M2 |
| M4 | API pública para la landing (validar enlace y registrar respuestas, RN-01) | Backend | M2 |
| M5 | Notificación a KIZUNA (outbox y reintentos) | Backend / Integración | M4 |
| M6 | Frontend Astro (landing, agradecimiento, enlace inválido) | Frontend | M4 |
| M7 | Infraestructura en Google Cloud y despliegue manual | Infraestructura | M1–M6 |
| M8 | Pruebas de punta a punta en Producción y entrega | Cierre | M7 |

---

## M0 — Base del proyecto y entorno local

**Requerimientos**

- Estructura del backend:
  ```
  yamaha-consent-api/
  ├─ app/
  │  ├─ main.py                # creación de la app, routers, middlewares
  │  ├─ core/                  # config (pydantic-settings), seguridad, logging
  │  ├─ db/                    # engine, session, base
  │  ├─ models/                # modelos SQLAlchemy
  │  ├─ schemas/               # modelos Pydantic (request/response)
  │  ├─ services/              # lógica de negocio (consents, links, notifications)
  │  ├─ integrations/          # twilio_client.py, kizuna_client.py
  │  ├─ api/v1/                # routers: kizuna.py, public.py, webhooks.py, health.py
  │  └─ utils/                 # normalización, enmascarado, tokens
  ├─ alembic/
  ├─ tests/
  ├─ mocks/
  │  └─ kizuna_mock/           # servicio simulado de KIZUNA (ver M5)
  ├─ Dockerfile
  ├─ docker-compose.yml        # postgres:16 + kizuna-mock en local
  ├─ .env.example
  └─ pyproject.toml
  ```
- `.env.example` con **todas** las variables de la sección 9.
- Logging estructurado en JSON con `request_id` por petición.
- Utilidad de enmascarado: documento `****5678`, teléfono `*****4321`.
- OpenAPI (Swagger) disponible en `/docs`. ⚠️ PENDIENTE-12: ¿debe quedar expuesto en Producción? Mientras tanto se controla con `DOCS_ENABLED`.
- `GET /health` verifica también la conexión a la base de datos: `200 {"status":"ok","database":"ok"}`; si la base no responde, `503 {"status":"error","database":"unreachable"}`.
- `docker compose up` levanta PostgreSQL y el mock de KIZUNA; la API se ejecuta en el host con `uv run uvicorn app.main:app --reload --port 8000`. Con `docker compose --profile api up` también se levanta la API en un contenedor (mismo `Dockerfile` que Cloud Run).

**Criterios de aceptación**

- `docker compose up` levanta PostgreSQL y el mock de KIZUNA, y la API responde `GET /health` → `200 {"status":"ok","database":"ok"}`.
- `ruff check` y `pytest` pasan sin errores.

---

## M1 — Base de datos (Cloud SQL – PostgreSQL)

### Requerimientos

- Fechas en `timestamptz` y almacenadas en **UTC**. En las respuestas de la API y en el callback se devuelven en ISO 8601 con el offset de `KIZUNA_TIMEZONE` (por defecto `America/Lima`, `-05:00`).
- La PK de `consents` es el **`transaction_id`** (el `IdentifierId` que envía KIZUNA). Las demás tablas usan PK `UUID` generada en la aplicación (`uuid4`) y se relacionan con `consents` por `transaction_id`.
- Todas las tablas llevan `created_at` y `updated_at`.
- **Borrado lógico:** columna `is_deleted` de tipo `SMALLINT NOT NULL DEFAULT 0` con `CHECK (is_deleted IN (0,1))`. Es el equivalente de `TINYINT` en PostgreSQL: `0` = vigente, `1` = borrado.

### Enums

| Enum | Valores |
|---|---|
| `consent_status` | `PENDIENTE`, `ACEPTADO`, `NO_ACEPTADO` |
| `whatsapp_status` | `queued`, `sent`, `delivered`, `read`, `failed`, `undelivered` (los valores de Twilio) |
| `notification_status` | `PENDIENTE`, `ENVIADO`, `FALLIDO` |

### Tabla `consents` (registro central, uno por transacción)

| Campo | Tipo | Nulo | Descripción |
|---|---|---|---|
| `transaction_id` | varchar(100) **PK** | no | ID único de la transacción enviado por KIZUNA (`IdentifierId`) |
| `customer_id` | varchar(20) | no | Identificador del cliente (`customerId`), normalizado (sección M2). Sin tipo de documento. Se conserva siempre |
| `dealer_code` | varchar(100) | no | Código del Dealer (`dealerCode`). Junto con `customer_id` identifica al cliente. Se conserva siempre |
| `dealer_name` | varchar(150) | sí | Nombre del Dealer (`dealerName`); se mostraba en el check 3 de la landing hasta la v1.9. Se actualiza en RN-04 si llega |
| `full_name` | varchar(250) | **sí** | Normalizado (`customerName`). **Se anula en el borrado lógico (RN-01)** |
| `phone` | char(9) | no | 9 dígitos, sin prefijo de país (`customerPhone`). **Se conserva siempre, por trazabilidad** (también tras el rechazo) |
| `email` | varchar(254) | sí | `customerEmail`. Opcional; un correo inválido se guarda como `null` (nunca rechaza la solicitud). Se actualiza en RN-04 si llega |
| `requested_at` | timestamptz | no | `requestDateTime` de KIZUNA (cualquier offset); si no llega, la hora del sistema al recibir la solicitud |
| `additional_info` | jsonb | sí | `additionalInfo`: campo libre para futuras integraciones (hoy sin campos definidos) |
| `status` | consent_status | no | Por defecto `PENDIENTE` |
| `consent_personal_data` | boolean | sí | Check 1. Nulo solo mientras está `PENDIENTE`; un check que llega `null` se guarda `false` |
| `consent_marketing_yamaha` | boolean | sí | Check 2. En RN-01 se guarda `false` (no se conservan las respuestas de marketing) |
| `consent_marketing_dealer` | boolean | sí | Check 3. En RN-01 se guarda `false`. Desde la v1.10 la landing no muestra el check 3 y envía siempre `false` |
| `responded_at` | timestamptz | sí | Fecha y hora de aceptación o rechazo |
| `is_deleted` | smallint | no | `0` por defecto; `1` = borrado lógico. `CHECK (is_deleted IN (0,1))` |
| `deleted_at` | timestamptz | sí | |
| `source_transaction_id` | varchar(100) FK → consents | sí | **Histórico:** solo en las **copias vinculadas** creadas hasta la v1.10 (RN-04 con un ID nuevo): el registro principal del que copiaban las respuestas. Desde la v1.11 no se escribe. `CHECK (source_transaction_id <> transaction_id)` |
| `created_at` / `updated_at` | timestamptz | no | |

- **Sin restricción única** sobre `customer_id` + `dealer_code`: un mismo cliente puede tener varios registros con el mismo Dealer (RN-05).
- **Índices:** `(customer_id, dealer_code, is_deleted)`, `status`, `created_at`, `source_transaction_id`.
- **Copias vinculadas (histórico, hasta la v1.10):** con `source_transaction_id` con el ID del principal, sin enlace ni WhatsApp; copiaban el estado y las respuestas del principal. Desde la v1.11 ya no se crean; las existentes se conservan como están y se consultan igual que cualquier registro.
- **Varios registros activos por cliente + Dealer** (v1.11): cada `IdentifierId` es un registro independiente. La migración `c3d8e1f0a9b2` quita el índice único parcial `uq_consents_active_customer_dealer` (hasta la v1.10, como máximo un principal activo por cliente + Dealer).

### Tabla `consent_requests` (historial de solicitudes recibidas desde KIZUNA)

| Campo | Tipo | Descripción |
|---|---|---|
| `id` | uuid PK | |
| `transaction_id` | varchar(100) | ID de transacción recibido en la solicitud |
| `consent_transaction_id` | varchar(100) FK → consents | Registro afectado |
| `action` | varchar(20) | `CREATED` o `UPDATED` (RN-04) |
| `received_at` | timestamptz | |

> No guarda el payload completo para no duplicar datos personales.

### Tabla `consent_links` (enlaces únicos de la landing)

| Campo | Tipo | Descripción |
|---|---|---|
| `id` | uuid PK | |
| `transaction_id` | varchar(100) FK → consents | |
| `token_hash` | char(64) UNIQUE | SHA-256 del token. **El token en claro nunca se guarda** |
| `expires_at` | timestamptz | `created_at + LINK_TTL_HOURS` (por defecto 168 h = 1 semana) |
| `used_at` | timestamptz null | Se marca al enviar las respuestas (un solo uso) |
| `created_at` | timestamptz | |

### Tabla `consent_evidence` (evidencia del consentimiento)

| Campo | Tipo | Descripción |
|---|---|---|
| `id` | uuid PK | |
| `transaction_id` | varchar(100) FK → consents | |
| `link_id` | uuid FK → consent_links | |
| `ip_address` | inet | Primera IP de `X-Forwarded-For` |
| `user_agent` | text | |
| `policy_version` | varchar(20) | `PRIVACY_POLICY_VERSION` |
| `policy_url` | text | `PRIVACY_POLICY_URL` |
| `answers` | jsonb | `{"personalDataConsent":bool,"marketingConsentYMDP":bool,"marketingConsentDEALER":bool}`, exactamente lo que envió el cliente (también en un rechazo y los `null`) |
| `submitted_at` | timestamptz | |

> **Decisión:** el borrado lógico **no** afecta esta tabla ni `whatsapp_messages`; solo se anula el nombre del cliente en `consents`.

### Tabla `whatsapp_messages`

| Campo | Tipo | Descripción |
|---|---|---|
| `id` | uuid PK | |
| `transaction_id` | varchar(100) FK → consents | |
| `link_id` | uuid FK → consent_links | |
| `twilio_message_sid` | varchar(64) UNIQUE null | Nulo si falló antes de llegar a Twilio |
| `to_phone` | varchar(30) | `whatsapp:+51XXXXXXXXX` (21 caracteres; 30 admite un número E.164 completo, ver PENDIENTE-10) |
| `content_sid` | varchar(64) | Plantilla usada |
| `status` | whatsapp_status | Último estado conocido |
| `error_code` | varchar(20) null | Código de error de Twilio |
| `error_message` | text null | |
| `created_at` / `updated_at` | timestamptz | |

### Tabla `whatsapp_message_events` (registro de cada callback de Twilio)

`id`, `message_id` FK, `status`, `error_code`, `raw_payload` jsonb, `received_at`.

- **UNIQUE (`message_id`, `status`)**: un evento por mensaje y estado; hace idempotente el webhook (migración `a43dda5e709f`).
- `raw_payload` guarda el formulario completo que envía Twilio (incluye el teléfono del cliente): no se loguea.

### Tabla `kizuna_notifications` (outbox de notificaciones a KIZUNA)

| Campo | Tipo | Descripción |
|---|---|---|
| `id` | uuid PK | |
| `transaction_id` | varchar(100) FK → consents | |
| `payload` | jsonb | Cuerpo enviado a KIZUNA (o al mock) |
| `target_url` | text | URL a la que se envió |
| `status` | notification_status | |
| `attempts` | int | Intentos realizados |
| `last_http_status` | int null | |
| `last_error` | text null | |
| `last_attempt_at` / `sent_at` | timestamptz null | |
| `claimed_at` | timestamptz null | Reclamo del envío (M5): se marca al reclamar la notificación (`SELECT ... FOR UPDATE SKIP LOCKED`) y se renueva en cada intento. Nulo = sin reclamar (migración `94fef8d63ecf`) |
| `kizuna_status` | varchar(30) null | (v1.8) `Status` de la última respuesta de KIZUNA que lo trajo (`Accepted`, `Superseded`, `Invalid`, `Mismatch`, `NotFound`, `Error`), también en los fallos. Ver `INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md`, 3.3 |

### Criterios de aceptación M1

- `alembic upgrade head` crea todo el esquema en una base vacía; `alembic downgrade base` lo revierte.
- `consents.transaction_id` es PK: insertar dos veces el mismo ID de transacción falla.
- Se pueden insertar dos registros con el mismo cliente + Dealer si el anterior tiene `is_deleted = 1`.
- Se pueden insertar varios registros activos del mismo cliente + Dealer (v1.11, migración `c3d8e1f0a9b2`); las copias vinculadas históricas siguen siendo filas válidas.
- `is_deleted` rechaza valores distintos de 0 y 1.
- La migración `b7c2d9e41f60` aplica el contrato de KIZUNA (v1.4): quita `document_type`, renombra `document_number` → `customer_id` y `dealer` → `dealer_code`, agrega `dealer_name`, `email` y `requested_at`, pasa a `false` el marketing nulo de los registros con respuesta y rearma el payload de las notificaciones `PENDIENTE`.

---

## M2 — Backend core y API para KIZUNA

### 2.1 Configuración y seguridad

- La configuración se carga con `pydantic-settings` (sección 9).
- **API Key** para los endpoints de KIZUNA:
  - Header: `X-API-Key` (nombre configurable con `API_KEY_HEADER`; el nombre del header no distingue mayúsculas, como en todo HTTP).
  - `API_KEY_ENABLED=true|false`. Con `false` **no se valida** (pruebas locales o con Postman). Al arrancar, si está en `false` se emite un log `WARNING`.
  - **Con `API_KEY_ENABLED=true` y `API_KEY` vacía (o solo espacios), la aplicación no arranca:** lanza una excepción (`InsecureConfigurationError`) y registra un log `CRITICAL`. En Cloud Run la revisión no queda activa y el despliegue falla. El chequeo se hace al arrancar la API, no al cargar la configuración, para no bloquear las migraciones de Alembic.
  - Comparación **exacta** y en tiempo constante (`secrets.compare_digest`, sobre bytes UTF-8): no se recortan espacios ni se ignoran mayúsculas en el valor.
  - Sin clave → `401 {"detail": "Falta la API Key"}`. Con clave inválida → `401 {"detail": "API Key inválida"}`.
  - Los rechazos se registran en el log con el motivo y la ruta, **nunca** con la clave recibida ni la IP.
  - La API Key se documenta en OpenAPI (esquema `ApiKey`, botón *Authorize* de Swagger).
  - **Producción (v1.7):** KIZUNA no usa la API Key. Llama a un servicio de Cloud Run privado (`consent-api-kizuna`) con un ID token de Google de una cuenta de servicio, que valida Cloud Run IAM; en ese servicio la API no pide la API Key (`INTEGRACION_KIZUNA_CLOUD_RUN_IAM.spec.md`). Este apartado sigue vigente en local y en el VPS de pruebas.
- Los endpoints públicos (`/api/v1/public/*`) **no** usan API Key: los protege el token del enlace.
- CORS: solo los orígenes de `CORS_ALLOWED_ORIGINS` (dominio de la landing). Se permiten únicamente `GET` y `POST` con el header `Content-Type`, sin credenciales (cookies), y se expone `X-Request-ID`. El header de la API Key **no** se permite desde el navegador: KIZUNA llama de servidor a servidor y no necesita CORS.

### 2.2 Normalización y validación de entrada

| Campo | Normalización | Validación |
|---|---|---|
| `IdentifierId` | — (se guarda tal cual) | Obligatorio, no vacío, máximo 100. v1.8: también se acepta como `identifierId` (los dos con valores distintos → `422`); las respuestas siguen con `IdentifierId` (`INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md`, 3.8) |
| `customerId` | Trim, quitar espacios y guiones, mayúsculas | Obligatorio. Alfanumérico, máximo 20. *Alfanumérico* = letras A–Z, **Ñ** y dígitos 0–9 (sin tildes). Sin tipo de documento |
| `customerName` | Trim, colapsar espacios múltiples, **MAYÚSCULAS conservando tildes y Ñ** (`str.upper()`) | Obligatorio, no vacío, máximo 250 |
| `customerPhone` | Quitar todo lo que no sea dígito; si quedan 11 dígitos y empieza con `51`, quitar `51` | Obligatorio. Exactamente **9 dígitos** (formato `XXXXXXXXX`) |
| `customerEmail` | Trim, minúsculas | Opcional. **Nunca rechaza la solicitud**: vacío, no texto o con formato inválido → `null` (log `WARNING` sin el valor) |
| `dealerCode` | Trim | Obligatorio, no vacío, máximo 100 |
| `dealerName` | Trim, colapsar espacios | Opcional; no rechaza la solicitud (no texto → `null`; más de 150 caracteres se recorta) |
| `requestDateTime` | — | Opcional. ISO 8601 con **cualquier offset**; sin offset se interpreta en `KIZUNA_TIMEZONE`. Si no llega, la hora del sistema. Formato inválido → `422` |
| `additionalInfo` | — | Objeto JSON opcional |

> Al enviar por Twilio, el teléfono se arma como `whatsapp:+51` + `phone`. ⚠️ PENDIENTE-10: los números extranjeros no son compatibles con la regla de 9 dígitos.

Un error de validación responde `422` con el detalle del campo: `{"detail": [{"type": "...", "loc": ["body", "_request", "customerPhone"], "msg": "..."}]}`. Los campos desconocidos se ignoran. Los mensajes (`msg`) están **en español**, incluidos los que genera Pydantic. La respuesta **no** devuelve el valor recibido (`input`), porque puede ser un dato personal.

**Otros errores HTTP**, también en español y en JSON (`{"detail": "..."}`). Se traducen los textos que generan FastAPI y Starlette; los mensajes propios en español pasan sin cambios:

| Caso | Respuesta |
|---|---|
| Ruta inexistente | `404 {"detail": "Recurso no encontrado"}` |
| Método no permitido | `405 {"detail": "Método no permitido"}` (se conserva el header `Allow`) |
| Cuerpo ilegible (p. ej. no está en UTF-8) | `400 {"detail": "No se pudo leer el cuerpo de la petición: debe ser JSON en UTF-8"}`. FastAPI lee el cuerpo antes de validar la API Key, así que este error puede llegar antes que un `401` |
| Error no controlado | `500 {"detail": "Error interno del servidor"}`, sin detalles internos (antes era texto plano en inglés) |
| Otro código sin detalle propio | Mensaje genérico en español según el código (por ejemplo `503 "Servicio no disponible"`) |

- El engine de SQLAlchemy usa `hide_parameters=True`: los errores de base de datos (por ejemplo un `IntegrityError` en el traceback de un `500`) no incluyen los parámetros del SQL, que traen datos personales.

### 2.3 `POST /api/v1/consents` — recepción desde KIZUNA (requiere API Key)

**Request** (contrato de KIZUNA: los datos van dentro de `_request`; los nombres de los campos en JSON son los de KIZUNA y en el código se usan los de las columnas)
```json
{
  "_request": {
    "IdentifierId": "100002001",
    "customerId": "76299887",
    "customerName": "Nombre",
    "customerPhone": "+51999111222",
    "customerEmail": "nombre@email.com",
    "dealerName": "ABC Motors",
    "dealerCode": "CL0001",
    "requestDateTime": "2026-11-02T10:35:00-05:00"
  }
}
```
- Obligatorios: `IdentifierId`, `customerId`, `customerName`, `customerPhone`, `dealerCode`. Opcionales: `customerEmail`, `dealerName`, `requestDateTime`, `additionalInfo`.
- Sin `_request` → `422`.

**Lógica** (en una transacción, bloqueando por `transaction_id`)

- **Bloqueo:** *advisory lock* de PostgreSQL (`pg_advisory_xact_lock`) por `transaction_id`, que se libera al terminar la transacción: un `SELECT ... FOR UPDATE` no alcanza, porque en el caso `CREATED` todavía no existe la fila que habría que bloquear. En un reenvío, además, `SELECT ... FOR UPDATE` sobre el registro (si el cliente está respondiendo en paralelo, M4, se espera a que termine). Hasta la v1.10 había otro lock por cliente + Dealer, que ya no hace falta.
- La lógica vive en `app/services/consents.py`; el router solo traduce el resultado a la respuesta HTTP.

1. Validar y normalizar.
2. **El `transaction_id` ya existe** (reenvío de la misma transacción) → **RN-04**: actualizar `full_name`, `phone`, `email` y `dealer_name` (estos dos solo si llegan) y `additional_info`, registrar `consent_requests` (`UPDATED`), **crear un enlace nuevo y enviar el WhatsApp (M3)** al teléfono recibido. Responder `200`.
   - Si estaba `NO_ACEPTADO` (`is_deleted = 1`) se **reactiva**: `status = PENDIENTE`, `is_deleted = 0`, `deleted_at`, los tres checks y `responded_at` en `null`, y el nombre de la solicitud. El rechazo anterior queda en `consent_evidence` y en su notificación. (Hasta la v1.10 respondía `409` sin modificar nada.)
   - Si estaba `ACEPTADO` conserva su estado y sus respuestas hasta que el cliente vuelva a responder (M4).
   - Los enlaces anteriores sin usar siguen vigentes hasta que el cliente responda con alguno (M4, paso 7).
   - Si el reenvío trae **otro `customerId` u otro `dealerCode`**, se conservan los del registro: solo se actualizan los datos del cliente, y se registra un log `WARNING`.
3. **`IdentifierId` nuevo** → crear `consents` con el `transaction_id` recibido (`PENDIENTE`, `is_deleted = 0`), registrar `consent_requests` (`CREATED`), crear `consent_links` con token nuevo y **enviar el WhatsApp (M3)**. Responder `201`. Vale aunque el cliente + Dealer tenga otros registros, activos, respondidos o rechazados (RN-03, RN-04, RN-05): no se tocan. (Hasta la v1.10, con un registro activo el ID nuevo se guardaba como copia vinculada, sin enlace ni WhatsApp, y se respondía `200` con el ID del principal.)
4. Si falla el envío por Twilio, el registro **se conserva**, el error queda en `whatsapp_messages` y la respuesta lo indica (no es un error 5xx). Una excepción inesperada del envío también se registra como `failed` (en el log solo va el tipo de error, porque el mensaje podría incluir el teléfono).

**Detalles de implementación**

- **`additionalInfo` en una actualización (RN-04):** si la solicitud **no** incluye el campo, se conserva el valor anterior; si lo incluye (aunque sea `null`), se reemplaza. `customerEmail` y `dealerName` solo reemplazan el valor anterior si llegan con un valor válido.
- **El WhatsApp se envía dentro de la transacción**, antes del commit. Si el commit fallara después del envío, KIZUNA reintenta y se crea un enlace nuevo.
- **Token del enlace:** `secrets.token_urlsafe(32)`; en `consent_links` solo se guarda el SHA-256 (`token_hash`) y `expires_at = created_at + LINK_TTL_HOURS`. El token en claro nunca se guarda ni se registra en logs.
- **Teléfono para el envío:** `whatsapp:+{PHONE_COUNTRY_PREFIX}{phone}`. Se guarda en `whatsapp_messages.to_phone` junto con `TWILIO_CONTENT_SID`.
- **Envío desacoplado:** el servicio usa la interfaz `WhatsAppSender` (`app/integrations/whatsapp.py`). Hasta M3 la implementación es `FakeWhatsAppSender`, que no envía nada: solo registra en el log (teléfono enmascarado, sin token) y responde `queued`.

**Response** (todas las respuestas de la API van en camelCase, con los nombres de KIZUNA)
```json
{
  "IdentifierId": "100002001",
  "result": "CREATED",
  "affectedIdentifierId": "100002001",
  "status": "PENDIENTE",
  "whatsapp": { "status": "queued", "errorCode": null }
}
```
- `result`: `CREATED` | `UPDATED`.
- `affectedIdentifierId`: siempre el `IdentifierId` recibido, el registro creado o reenviado (se conserva por contrato; hasta la v1.10, en RN-04 con un ID nuevo era el registro principal activo).
- `status`: el del registro después de la solicitud (`PENDIENTE`, o `ACEPTADO` en el reenvío de un registro aceptado).
- `whatsapp` trae el estado del envío en `CREATED` y en `UPDATED` (hasta la v1.10, `null` en `UPDATED`).

### 2.4 Endpoints de consulta (requieren API Key)

- `GET /api/v1/consents/{IdentifierId}` → un registro (`404` si no existe).
- `GET /api/v1/consents?customerId=76299887&dealerCode=CL0001` → **lista** de registros de ese cliente (y Dealer, opcional), ordenada por `created_at` descendente (a igual fecha, por `transaction_id` descendente). Incluye los borrados lógicamente y las copias vinculadas. Sin resultados → `200 []`. Sin paginación.
- Ambas consultas devuelven también las **copias vinculadas** creadas hasta la v1.10, con el mismo formato (la respuesta **no** incluye `source_transaction_id`).
- El `customerId` de la consulta se normaliza igual que al registrarlo. El `IdentifierId` de la ruta se compara exacto.
- Fechas en ISO 8601 con el offset de `KIZUNA_TIMEZONE`, sin fracciones de segundo (p. ej. `2026-11-02T13:35:00-05:00`).
- `404 {"detail": "No existe un registro con ese IdentifierId"}` si el ID no existe.

**Response (un registro)**
```json
{
  "IdentifierId": "100002001",
  "customerId": "76299887",
  "dealerCode": "CL0001",
  "dealerName": "ABC Motors",
  "status": "ACEPTADO",
  "personalDataConsent": true,
  "marketingConsentYMDP": false,
  "marketingConsentDEALER": true,
  "consentDateTime": "2026-11-02T13:35:00-05:00",
  "requestDateTime": "2026-11-02T10:35:00-05:00",
  "isDeleted": 0,
  "createdAt": "2026-11-02T10:35:02-05:00"
}
```
- La respuesta **no** incluye nombre, teléfono ni correo.
- Los checks usan los mismos nombres que el callback (M5) y solo valen `null` mientras el registro está `PENDIENTE` (`consentDateTime` también).
- Si el registro está en `NO_ACEPTADO` (`isDeleted = 1`), `marketingConsentYMDP` y `marketingConsentDEALER` valen `false`.

### Criterios de aceptación M2

- Tests: creación (201); RN-04 con el mismo `IdentifierId` (200, datos actualizados, enlace y WhatsApp nuevos, también si estaba `ACEPTADO` o `NO_ACEPTADO`); `IdentifierId` nuevo con otro registro del mismo cliente + Dealer (201, registro independiente, el anterior no cambia); RN-03 mismo cliente con otro Dealer (201); RN-05 nueva compra tras un rechazo (201, registro y WhatsApp nuevos); validaciones (422); campos opcionales que no rechazan (`customerEmail` inválido, sin `requestDateTime`); API Key (401) y bypass con `API_KEY_ENABLED=false`.
- Tests unitarios de normalización: tildes y Ñ conservadas, espacios colapsados, teléfono `+51 987-654-321` → `987654321`.

---

## M3 — Integración con Twilio WhatsApp

### Requerimientos

- Línea **nueva y exclusiva** en la cuenta Twilio de Yamaha, distinta del número de su chatbot, registrada como remitente de WhatsApp. El nombre visible del remitente es ⚠️ PENDIENTE-11.
- Envío mediante **Content API**: `messages.create(from_=TWILIO_WHATSAPP_FROM, to="whatsapp:+51...", content_sid=TWILIO_CONTENT_SID, content_variables=json.dumps({...}), status_callback=TWILIO_STATUS_CALLBACK_URL)`. Implementado en `app/integrations/twilio_client.py` (`TwilioWhatsAppSender`).
- **Interruptor `TWILIO_SEND_ENABLED`** (por defecto `false` en `.env.example`): con `false` se usa `FakeWhatsAppSender` y no se envía ningún mensaje real (desarrollo); con `true`, `TwilioWhatsAppSender`.
  - Con `false`, el mensaje queda en `whatsapp_messages` como `queued` sin SID (no hay un estado "simulado") y al arrancar se registra un log `WARNING`.
  - Con `true` y `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM` o `TWILIO_CONTENT_SID` vacías, o con `TWILIO_WHATSAPP_FROM` sin el formato `whatsapp:+<número>`, **la aplicación no arranca** (`TwilioConfigurationError`, log `CRITICAL`) y el despliegue falla.
  - Sin `TWILIO_STATUS_CALLBACK_URL` la aplicación arranca con un log `WARNING`: el mensaje se envía sin `status_callback` y su estado no avanza de `queued`.
- **Detalles del envío:**
  - El SDK de Twilio es síncrono: se ejecuta en un hilo (`asyncio.to_thread`) con timeout `TWILIO_TIMEOUT_SECONDS`, porque el envío ocurre dentro de la transacción de `POST /api/v1/consents` (con el bloqueo del cliente tomado).
  - Un error de Twilio (`TwilioRestException`) se guarda como `failed` con su `error_code` y su mensaje original (sin el prefijo `"Unable to create record: "` que agrega el SDK). Un error sin respuesta de Twilio (red, timeout, SSL) se guarda como `failed` sin código. En ningún caso se devuelve 5xx.
  - Los estados que Twilio puede devolver al crear el mensaje y que no están en `whatsapp_status` (`accepted`, `sending`, `scheduled`) se guardan como `queued`.
  - En el log no van el token ni el teléfono completo; solo el `transaction_id`, el teléfono enmascarado, el SID, el estado y el código de error.
- **Plantilla con botón** (decisión): tipo de contenido **Call to Action** (`twilio/call-to-action`) de Twilio Content API.
  - **Cuerpo** (texto final lo define Yamaha **antes** de crear la plantilla; texto base):
    > Estimado cliente, `<MENSAJE_POR_DEFINIR>` Ingrese al siguiente enlace para firmar el consentimiento.
  - **Botón URL:** etiqueta **"Revisar autorizaciones"** → `https://<DOMINIO_LANDING>/?t={{1}}`.
  - Meta exige que el **dominio del botón sea fijo** en la plantilla y que solo el final de la URL sea variable. Por eso el **dominio final de la landing (PENDIENTE-15) debe estar definido antes de crear la plantilla**.
  - Variable de plantilla: `{{1}}` = token del enlace. Al enviar: `content_variables={"1": token}`.
  - El mockup `./assets/mockup-whatsapp.png` muestra la URL dentro del texto; queda reemplazado por el botón.
  - **Orden de trabajo:** (1) Yamaha cierra el texto final → (2) se define el dominio → (3) se crea la plantilla en Twilio → (4) aprobación de Meta → (5) se configura `TWILIO_CONTENT_SID`.
- El token se genera con `secrets.token_urlsafe(32)` (seguro para URL). La URL completa que verá el cliente es `{LANDING_BASE_URL}/?t={token}`.
- Compatible con Android e iOS (lo garantiza WhatsApp; no hay desarrollo nativo).

### Webhook `POST /api/v1/webhooks/twilio/status`

- Recibe los callbacks de estado de Twilio (`application/x-www-form-urlencoded`): `MessageSid`, `MessageStatus`, `ErrorCode`, `ErrorMessage`. Implementado en `app/api/v1/webhooks.py` y `app/services/whatsapp_status.py`. **No usa API Key**: lo protege la firma.
- **Valida la firma** `X-Twilio-Signature` con `twilio.request_validator.RequestValidator` y `TWILIO_AUTH_TOKEN`, sobre todos los parámetros recibidos. La validación se puede apagar con `TWILIO_SIGNATURE_VALIDATION_ENABLED=false` (solo para local, **(propuesta)**).
  - Sin header → `403 {"detail": "Falta la firma de Twilio"}`. Firma inválida → `403 {"detail": "Firma de Twilio inválida"}`. En ambos casos no se guarda nada y se registra un `WARNING` (sin la firma ni el payload).
  - La firma se valida contra `TWILIO_STATUS_CALLBACK_URL` (la URL que Twilio firma) y, si no coincide, contra la URL de la petición. Detrás de Cloud Run la aplicación ve la petición como `http` interno, por eso la URL configurada es la principal.
  - Con la validación encendida y `TWILIO_AUTH_TOKEN` vacío se rechazan todos los callbacks y al arrancar se registra un `WARNING`. Con la validación apagada también se registra un `WARNING` al arrancar. **En ninguno de los dos casos se impide el arranque**, tampoco con `APP_ENV=production` (decisión del 27/10/2026, puede revisarse).
- Guarda el evento en `whatsapp_message_events` y actualiza `whatsapp_messages.status`, `error_code` y `error_message` (este último truncado a 1000 caracteres).
- **El estado no retrocede.** Twilio puede entregar los callbacks desordenados. Todos se guardan como eventos, pero `whatsapp_messages.status` solo cambia si el estado nuevo está más avanzado: `queued` → `sent` → `delivered` / `failed` / `undelivered` → `read`. `delivered`, `failed` y `undelivered` tienen el mismo nivel: un `delivered` atrasado no cambia un `failed` ni al revés, y uno atrasado no deshace un `read`.
- Los estados intermedios `accepted`, `sending` y `scheduled` se registran como `queued`, igual que al crear el mensaje.
- Es **idempotente**: un evento por mensaje y estado (UNIQUE + `INSERT ... ON CONFLICT DO NOTHING`). Un callback repetido, aunque lleguen dos a la vez, no crea otro evento ni vuelve a modificar el mensaje.
- Responde `204` sin cuerpo, también cuando el callback se ignora: repetido, con un `MessageSid` que no es de este sistema o con un estado que `whatsapp_status` no contempla (p. ej. `canceled`). Los dos últimos casos registran un `WARNING`. Si un callback llegara antes del commit de `POST /api/v1/consents` se ignoraría como SID desconocido; los callbacks siguientes corrigen el estado.
- Sin `MessageSid` o `MessageStatus` → `422` en español (mismo formato que el resto de la API).
- Pruebas locales con **ngrok** apuntando `TWILIO_STATUS_CALLBACK_URL` al túnel.

### Criterios de aceptación M3

- Un mensaje real llega a un número de prueba con el botón "Revisar autorizaciones", el botón abre la landing con el token correcto y el estado avanza `queued → sent → delivered → read` en la base de datos.
- Un envío a un número inválido registra `failed` o `undelivered` con su `error_code`.
- Tests con el cliente de Twilio simulado (mock).

---

## M4 — API pública para la landing (RN-01)

### `GET /api/v1/public/consent-links/{token}` — validar enlace

Busca por `sha256(token)`.

**Response 200**
```json
{
  "linkStatus": "VALID",
  "privacyPolicyUrl": "https://...",
  "dealerName": "ABC Motors"
}
```
- Implementado en `app/api/v1/public.py` y `app/services/consent_links.py`. Los endpoints públicos **no usan API Key**.
- `linkStatus`: `VALID` | `EXPIRED` (`now > expires_at`) | `USED` (`used_at` no nulo). Un enlace usado y además vencido es `USED` (el cliente ya respondió). Un enlace vencido o usado responde `200` con su `linkStatus`.
- Token inexistente → `404 {"detail": "El enlace no existe"}` (la landing lo trata igual que un enlace inválido).
- `privacyPolicyUrl` vale `null` si `PRIVACY_POLICY_URL` no está configurada (PENDIENTE-14).
- `dealerName`: el `dealerName` que envió KIZUNA (PENDIENTE-05 resuelto), o `null` si KIZUNA no lo envió. La landing lo mostraba en el check 3 (con `null`, "DEALER") hasta la v1.9; desde la v1.10 el check 3 está oculto y la landing no lo usa, pero sigue en la respuesta (contrato).
- **No** devuelve datos personales.

### `POST /api/v1/public/consent-links/{token}/submit` — registrar respuestas

**Request**
```json
{ "personalDataConsent": true, "marketingConsentYMDP": false, "marketingConsentDEALER": true }
```

- Los valores deben ser booleanos de JSON (`true`/`false`) o `null`: `"true"` o `1` se rechazan, igual que los campos extra → `422` en español. Es evidencia legal: no se interpreta el valor.
- Un check en `null` (o que no se envía) **se registra como `false`** en `consents` y en el callback (decisión del 05/11/2026); la evidencia guarda el `null` tal cual. `personalDataConsent` en `null` es un rechazo (RN-01).

**Lógica (en una sola transacción de base de datos)**
1. Validar el enlace: si es `EXPIRED` o `USED` → `410 Gone` con `{"detail", "linkStatus"}`: `"El enlace venció"` (`EXPIRED`) o `"El enlace ya fue utilizado"` (`USED`). Token inexistente → `404`. En ningún caso se modifica nada.
2. Bloquear la fila (`SELECT ... FOR UPDATE`) para evitar doble envío. **El bloqueo se toma antes de validar el paso 1**: así, de dos envíos simultáneos el segundo espera, ve `used_at` y recibe `410 USED`. Después se bloquea también la fila del registro (la misma que bloquea un reenvío de `POST /api/v1/consents`).
3. Registrar `consent_evidence` (IP, user agent, versión y URL de la política, respuestas, fecha).
   - `answers` guarda **exactamente lo que envió el cliente**, también el marketing marcado en un rechazo (RN-01 anula el marketing en `consents`, no en la evidencia).
   - IP: la **primera** de `X-Forwarded-For` (se mantiene así para no depender de la nube de despliegue; en Cloud Run ese valor lo puede escribir el propio cliente). Sin el header, la IP de la conexión (local). Si no es una IP válida se guarda `null` y la respuesta se registra igual.
   - `user_agent` tal cual (o `null` si no viene). `policy_url` guarda `""` si `PRIVACY_POLICY_URL` no está configurada (PENDIENTE-14).
   - `submitted_at`, `responded_at`, `used_at` y `deleted_at` (en RN-01) llevan el mismo instante.
4. Si `personalDataConsent = true` → `status = ACEPTADO` y se guardan los 3 valores (`null` → `false`). Si el registro ya tenía una respuesta (de un envío anterior, RN-04), se reemplaza.
5. Si `personalDataConsent` es `false` o `null` → **RN-01** (prevalece; se acepta el envío con todos los checks desmarcados):
   - `status = NO_ACEPTADO`, `consent_personal_data = false`.
   - **Borrado lógico:** `full_name = null`, `is_deleted = 1`, `deleted_at = now()`.
   - `consent_marketing_yamaha = false` y `consent_marketing_dealer = false` (RN-01: no se conservan las respuestas de marketing).
   - Se conservan: `transaction_id`, `customer_id`, `dealer_code`, `dealer_name`, `phone` (por trazabilidad), `email`, `additional_info`, `consent_evidence` y `whatsapp_messages`.
6. `responded_at = now()` y `consent_links.used_at = now()`.
7. **Una respuesta por transacción y envío (v1.11):** los demás enlaces sin usar de esa transacción quedan usados (`used_at = now()`); la landing los muestra como usados. (Hasta la v1.10 este paso copiaba la respuesta a las copias vinculadas `PENDIENTE`.)
8. Crear en `kizuna_notifications` (`PENDIENTE`) **un registro** para esta respuesta y disparar el envío (M5) **después del commit**. Antes, las notificaciones anteriores de esa transacción que aún no se enviaron (`PENDIENTE` o `FALLIDO`) pasan a `FALLIDO` con `last_error` = "Reemplazada por una respuesta más reciente" (con el error anterior entre paréntesis), para que KIZUNA no reciba una respuesta vieja después de la nueva.
   - Implementado en `app/services/kizuna_notifications.py`: `enqueue_notifications()` crea las filas con el payload de `build_kizuna_payload()` (`app/integrations/kizuna_client.py`) y `target_url = KIZUNA_CALLBACK_URL`. El router dispara `KizunaNotifier.dispatch()` como `BackgroundTask` (envío y reintentos: M5).
9. Responder `200 {"status":"ACEPTADO"|"NO_ACEPTADO"}`. La landing redirige a `/gracias` en ambos casos.

### Criterios de aceptación M4

- Tests: aceptación completa; aceptación con marketing en `false`; RN-01 con los tres checks desmarcados (verificar `full_name = null`, `marketing_* = false`, `is_deleted = 1` y `customer_id`, `dealer_code` y transacción conservados); checks en `null` registrados como `false`; enlace vencido (410); enlace usado (410); doble envío concurrente (solo uno se registra).
- Varios envíos de una transacción (v1.11): al responder con un enlace, los demás quedan usados; una respuesta nueva reemplaza a la anterior y deja reemplazadas sus notificaciones sin enviar; un registro rechazado y reenviado se puede aceptar.

---

## M5 — Notificación a KIZUNA (outbox y reintentos)

### Requerimientos

- Tras el envío del cliente (M4), el backend hace `POST` a `KIZUNA_CALLBACK_URL` con la respuesta final.
- **Una petición por cada respuesta del cliente**, con el `IdentifierId` de su registro y su propia fila en `kizuna_notifications` (reintentos independientes). Desde la v1.11 un mismo `IdentifierId` puede responderse más de una vez (reenvío de KIZUNA, RN-04): las notificaciones anteriores sin enviar quedan reemplazadas (M4, paso 8) y un envío en curso se detiene en su próximo intento (si KIZUNA ya la recibió, queda `ENVIADO`).
- `POST /api/v1/consents` no crea notificaciones: solo la respuesta del cliente (M4). (Hasta la v1.10 se notificaba también cada copia vinculada, incluida la que nacía con la respuesta del principal.)
- Implementado en `app/integrations/kizuna_client.py` (`build_kizuna_payload()`, `KizunaClient`: un intento) y `app/services/kizuna_notifications.py` (`KizunaNotifier`: outbox, reclamo, reintentos y reproceso).
- **Interruptor:** `KIZUNA_CALLBACK_ENABLED=true|false`. Con `false`, **no se dispara ninguna petición**: la notificación se guarda en `kizuna_notifications` con estado `PENDIENTE` y se registra en el log que el envío está desactivado. Por defecto en `.env.example`: `false`.
- **Mientras no exista el endpoint real de KIZUNA**, el envío apunta a un **mock** (ver más abajo). Pasar al endpoint real solo debe requerir la URL y la autenticación por variables de entorno. Los campos se arman en **una sola función** (`build_kizuna_payload()` en `integrations/kizuna_client.py`).
- **Reintentos:** 1 intento inicial + **hasta 3 reintentos** (`KIZUNA_CALLBACK_MAX_RETRIES=3`), con espera configurable entre intentos (`KIZUNA_CALLBACK_BACKOFF_SECONDS`, por ejemplo `5,30,120`) y timeout por intento (`KIZUNA_CALLBACK_TIMEOUT_SECONDS`).
  - La espera `KIZUNA_CALLBACK_BACKOFF_SECONDS[i]` va antes del reintento `i+1`. Si hay más reintentos que valores, se repite el último; sin valores, no hay espera. El header `Retry-After` de un `429` no se usa.
  - `KIZUNA_CALLBACK_TIMEOUT_SECONDS` limita el **intento completo** (no solo cada etapa de la conexión).
- Se reintenta ante error de red, timeout o respuesta `5xx`/`429`. Ante otros `4xx` se marca `FALLIDO` sin reintentar **(propuesta)**. Éxito = `2xx` según la respuesta de KIZUNA (v1.8: `Accepted` o `Superseded`; un `2xx` con `Received=false` es `FALLIDO`; tabla completa en `INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md`, 3.3). Un `3xx` no se sigue y se marca `FALLIDO` sin reintentar.
- Cada intento actualiza `kizuna_notifications` (`attempts`, `last_http_status`, `last_error`, `last_attempt_at`) con su propio commit: durante el envío y la espera entre intentos no queda ninguna transacción abierta. Si se agotan los reintentos → `FALLIDO` y log `ERROR`. El endpoint de consulta (M2) sigue siendo la vía de respaldo.
  - `last_error`: `HTTP <código>: <cuerpo>` (cuerpo truncado a 500 caracteres; puede traer el identificador del cliente, por eso **no** va al log) o el tipo de error de red o timeout. En un envío exitoso queda en `null`.
  - En el log solo van el `IdentifierId`, el ID de la notificación, el intento y el código HTTP: nunca el payload ni el valor de autenticación.
- La notificación guarda su `payload` y su `target_url` al crearse: se envía eso aunque después cambie la variable de entorno.
- Las notificaciones se envían **en paralelo**: los reintentos de una no retrasan a las demás.
- Ejecución: `BackgroundTasks` de FastAPI después del commit. En Cloud Run se requiere **CPU siempre asignada** (M7) para que la tarea no se congele. *(Alternativa si se requiere más robustez: Cloud Tasks.)*
- **Reclamo (una sola instancia envía cada notificación):** antes de enviar, la notificación se reclama con `SELECT ... FOR UPDATE SKIP LOCKED` en una transacción corta, que marca `kizuna_notifications.claimed_at`. El reclamo se renueva en cada intento. Una notificación reclamada por otra instancia (con el reclamo vigente) no se envía. Con `KIZUNA_CALLBACK_ENABLED=false` no se reclama.
- **Reproceso al arrancar** (decisión del 27/10/2026): si `KIZUNA_CALLBACK_ENABLED=true`, al arrancar la app se reclaman y envían en segundo plano (sin retrasar el arranque; de la más antigua a la más reciente, hasta 10 a la vez) todas las notificaciones `PENDIENTE`:
  - **sin reclamar**: todas, antiguas y recientes, incluidas las acumuladas mientras el envío estaba apagado;
  - con el **reclamo vencido**: más de `KIZUNA_CALLBACK_REPROCESS_AFTER_MINUTES` (por defecto 10) sin intento, porque la instancia que las enviaba se reinició. Conservan sus intentos anteriores.
  - Al apagar la app, el reproceso en curso se cancela; lo que quede conserva su reclamo y se retoma cuando venza.
  - `FALLIDO` y `ENVIADO` no se reprocesan.
- **Arranque:** con `KIZUNA_CALLBACK_ENABLED=false` → log `WARNING`. Con `true` y sin `KIZUNA_CALLBACK_URL`, o con `KIZUNA_CALLBACK_AUTH_HEADER` sin `KIZUNA_CALLBACK_AUTH_VALUE` → **la aplicación no arranca** (`KizunaConfigurationError`). Si `KIZUNA_CALLBACK_REPROCESS_AFTER_MINUTES` no supera la espera más larga entre intentos más el timeout → log `WARNING` (otra instancia podría reclamar una notificación a mitad de sus reintentos y KIZUNA la recibiría dos veces).

### Contrato del callback (definido por KIZUNA; v1.8)

Desde la v1.8 el contrato, la autenticación y la respuesta del callback se rigen por
`INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md` (documentación de KIZUNA del 21/11/2026). Resumen:

- **Consent Response API** de KIZUNA: `POST <base>/api/consent/consent-response` (`<base>` de UAT: en ese spec, que
  vive solo en el workspace; Producción: ⚠️ PENDIENTE-38 de ese spec), `Content-Type: application/json`,
  `Authorization: Bearer <access_token>`. Un resultado por llamada (sin lotes). Cuerpo plano, sin `_request`:

```json
{
  "identifierId": "100002001",
  "customerId": "76299887",
  "dealerCode": "CL0001",
  "consentDateTime": "2026-11-02T13:35:00-05:00",
  "personalDataConsent": true,
  "marketingConsentYMDP": false,
  "marketingConsentDealer": false
}
```
- Cambian solo dos nombres respecto de la v1.4: `IdentifierId` → `identifierId` y `marketingConsentDEALER` → `marketingConsentDealer`. Las respuestas de los endpoints de KIZUNA de la API (M2) **no** cambian.
- `consentDateTime` = `responded_at` con la hora de Lima (`KIZUNA_TIMEZONE`, `-05:00`), sin fracciones de segundo.
- Los checks **nunca van en `null`**: un check no marcado o en `null` va en `false`, y en `NO_ACEPTADO` (RN-01) el marketing va en `false`.
- No lleva estado: el rechazo se reconoce por `personalDataConsent = false`.
- **Autenticación:** el **Token API propio de KIZUNA** (`POST <base>/token`, OAuth 2.0 *password grant*: `grant_type=password`, `username`, `password`; token de 3600 s), con `KIZUNA_CALLBACK_AUTH_MODE=oauth2` y `KIZUNA_OAUTH_GRANT_TYPE=password`. Se conservan el grant `client_credentials` (`INTEGRACION_KIZUNA_OAUTH2.spec.md`, historial) y el header configurable (modo `header`).
- **Respuesta de KIZUNA:** `{"IdentifierId", "Received", "Status", "Message"}`. `200 Accepted` y `200 Superseded` → `ENVIADO`; `400 Invalid`/`Mismatch`, `404 NotFound` y demás `4xx` → `FALLIDO` sin reintentar; `500`/`503` → reintento. El `Status` se guarda en `kizuna_notifications.kizuna_status`.

### Mock de KIZUNA (`mocks/kizuna_mock/`)

- Mini aplicación FastAPI levantada con `docker compose` (servicio `kizuna-mock`, puerto `8081`).
- v1.8: imita las rutas reales de KIZUNA (`<base>` = `http://localhost:8081/ymdp_api`): `POST /ymdp_api/token` (password grant, credenciales `MOCK_USERNAME`/`MOCK_PASSWORD`) y `POST /ymdp_api/api/consent/consent-response`, que valida el contrato (checks booleanos, sin `null`), lo registra en el log (enmascarando el `customerId`) y responde con el cuerpo de KIZUNA (`MOCK_CONSENT_STATUS` fuerza `Accepted`, `Superseded`, `Mismatch`, `NotFound` o `Error`). Detalle en `INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md`, 3.7. `POST /kizuna/consent-result` se conserva como alias (mismo contrato).
- Para simular fallos y probar los reintentos: `MOCK_FAIL_TIMES=N` (responde `500` las primeras N veces) y `MOCK_RESPONSE_DELAY_SECONDS` (simula un timeout).
- `GET /kizuna/received`: lista los payloads recibidos (útil en pruebas).
- Valor local: `KIZUNA_CALLBACK_URL=http://localhost:8081/ymdp_api/api/consent/consent-response` si la API corre en el host (`uv run uvicorn`), o `http://kizuna-mock:8081/ymdp_api/api/consent/consent-response` si corre dentro de docker compose (el compose lo fija).
- `DELETE /kizuna/received`: reinicia el contador y la lista de payloads (útil entre pruebas).
- El mock **no se despliega** en Producción.

### Criterios de aceptación M5

- Con `KIZUNA_CALLBACK_ENABLED=false` no sale ninguna petición HTTP y la notificación queda `PENDIENTE`.
- Con el mock en `MOCK_FAIL_TIMES=3` → `ENVIADO` con `attempts = 4`.
- Con el mock fallando siempre → `FALLIDO` con `attempts = 4`.
- Cambiar al endpoint real solo requiere modificar variables de entorno.

---

## M6 — Frontend (Astro)

### Requerimientos generales

- Astro con `output: 'static'`, TypeScript, sin frameworks de UI. El JavaScript del formulario va en un `<script>` de la página.
- Diseño **mobile-first** y responsive (también para escritorio), fiel a `./assets/mockup-landing.png`: header con el logo de Yamaha y "Privacidad y consentimiento", fondo gris claro y botón azul de ancho completo.
  - **Logo** (v1.13, pedido del responsable del 03/12/2026): en lugar del texto "YAMAHA" del mockup, el header de todas las páginas muestra el logo oficial que entregó el responsable (`logo.jpg`: emblema, "YAMAHA" en rojo y el lema "Revs Your Heart"), completo y sin cambios salvo su fondo gris claro (`#F7F7F7`), que se vuelve transparente para no dejar un recuadro sobre el header blanco. Alto: 40 px en móvil y 48 px desde 640 px; texto alternativo "Yamaha". "Privacidad y consentimiento" sigue a la derecha.
- Variable de build: `PUBLIC_API_BASE_URL`. Hasta la v1.4 también `PUBLIC_PRIVACY_POLICY_URL`; desde la v1.5 la landing ya no usa la URL de la política (su texto va en un pop-up, ver la página `/`). El backend sigue guardando `PRIVACY_POLICY_URL` en la evidencia (⚠️ PENDIENTE-14).
- Accesibilidad: `<label>` asociados a los checkboxes, foco visible y contraste AA.

### Páginas

**1. `/` — Landing (`/?t={token}`)**
- Al cargar: si no hay token, ir a `/enlace-invalido`. Si lo hay, `GET /public/consent-links/{token}`; si responde `EXPIRED`, `USED` o `404`, ir a `/enlace-invalido` (con motivo por query, por ejemplo `?motivo=vencido`).
- Mientras valida, mostrar un indicador de carga.
- Textos (etiqueta, título y botón del mockup; intro y checks desde la v1.10, decisión del responsable del 29/11/2026), tal cual:
  - Título de bienvenida (v1.14, pedido del responsable del 22/12/2026), en la parte superior, antes de la etiqueta: **¡Bienvenido a Yamaha!** (`<h1>` de la página; "Tu privacidad es importante" pasa a `<h2>`)
  - Etiqueta: **AUTORIZACIÓN DE DATOS**
  - Título: **Tu privacidad es importante**
  - Intro: "Antes de continuar, revisa el aviso de privacidad y selecciona las autorizaciones que deseas otorgar."
  - Check 1 (`personalDataConsent`): "Declaro haber leído el presente [**aviso de privacidad**] y conocer las condiciones de tratamiento de mis datos personales para las finalidades necesarias." (sin asterisco, ya que se quitó la nota de obligatoriedad). "aviso de privacidad" es el único enlace al pop-up de la política: en negrita, azul y subrayado.
  - Check 2 (`marketingConsentYMDP`): "Acepto el tratamiento de mis datos personales para recibir beneficios exclusivos, promociones especiales, novedades de la marca, lanzamientos, campañas de mantenimiento y seguridad, opciones de financiamiento, así como recomendaciones y ofertas." Sin enlace. **Depende del check 1** (v1.12, decisión del responsable del 30/11/2026): solo se puede marcar con el check 1 marcado. Mientras el check 1 está desmarcado, el check 2 está **desmarcado y deshabilitado**, solo atenuado (casilla y texto en gris, sin texto adicional). Al desmarcar el check 1 (directamente, con **Cancelar** o con **Escape** del pop-up) el check 2 se desmarca y se deshabilita; al marcarlo (directamente o con **Aceptar**) se habilita, sin marcarse solo.
  - Check 3 (`marketingConsentDEALER`): **no se muestra** desde la v1.10. La landing lo envía siempre en `false` (la API sigue exigiendo los tres campos). Yamaha confirmó que es así por ahora (29/11/2026).
  - Botón: **ENVIAR** (deshabilitado y atenuado mientras el check 1 no esté marcado, v1.14)
- Hasta la v1.9 los textos eran los del mockup ("Acepto la [política de privacidad]", "Autorizo a **YAMAHA**…" y "Autorizo al **DEALER**…", con `dealerName` en lugar de "DEALER"), con un enlace a la política en cada check.
- Los checkboxes inician **desmarcados**. Marcado = aceptado; desmarcado = rechazado.
- **Política de privacidad en un pop-up** (v1.5, decisión del responsable del 17/11/2026): en las primeras pruebas, abrir la política en una pestaña nueva confundía al cliente. Cada "[política de privacidad]" de los checks (desde la v1.10, solo el "[aviso de privacidad]" del check 1) abre, **en la misma página**, un pop-up modal con el texto de la política y dos botones abajo: **Aceptar** y **Cancelar**.
  - **Aceptar** marca el check del enlace que abrió el pop-up; **Cancelar** lo desmarca. Cerrar con la tecla **Escape** equivale a Cancelar. El clic en el enlace no cambia el check por sí solo, y los otros checks no cambian.
  - Los checks se pueden seguir marcando y desmarcando directamente, sin abrir el pop-up (no hay validación que obligue a leer la política).
  - **Texto (v1.9, 29/11/2026):** copia tal cual del aviso de privacidad que entregó el responsable en Word ("CPB - CPB - Aviso de privacidad de tratamiento de datos de clientes - Yamaha Peru(260303.1)(260554.1).docx", título "AVISO DE PRIVACIDAD – FICHA DE CLIENTES"), que reemplaza a la copia de la página oficial `https://www.yamaha-motor.com.pe/politicas-privacidad` (v1.5, 17/11/2026). Se conservan su redacción, mayúsculas, puntuación y erratas, la numeración de sus finalidades (1 necesarias y 2 adicionales, que cita el "PERÍODO DE TRATAMIENTO"), sus viñetas y sus dos tablas de terceros (nombre o razón social, domicilio y país, finalidad de transferencia). Su único enlace es el correo `protecciondedatos@yamaha.com.pe` (`mailto:`). Las tablas son tablas normales desde 640 px; en móvil cada tercero se apila con sus etiquetas. Si Yamaha cambia el aviso, se actualiza la copia y `PRIVACY_POLICY_VERSION` del backend (hoy `v2`; ⚠️ PENDIENTE-14: Yamaha confirma la URL y la versión vigentes).
  - Título del pop-up: "Políticas de Privacidad" (el de la página oficial, sin cambio); el título del Word va como primera línea del texto. Mientras está abierto, la página de fondo no se desplaza; el texto se desplaza dentro del pop-up y los botones quedan siempre a la vista.
- **Check 1 obligatorio** (v1.14, pedido del responsable del 22/12/2026; reemplaza en la landing al "ENVIAR siempre habilitado" de RN-01): el botón ENVIAR nace **deshabilitado** y se habilita **solo con el check 1 marcado** (directamente o con **Aceptar** del pop-up); al desmarcarlo (también con **Cancelar** o **Escape**) se vuelve a deshabilitar. El check 2 sigue siendo opcional. No hay mensaje de validación ni diálogo de confirmación, y se mantiene **eliminada** del mockup la frase "* Autorización obligatoria para continuar". La API sigue aceptando cualquier combinación (RN-01).
- Al enviar: deshabilitar el botón (evitar doble clic), `POST /submit` y, si la respuesta es exitosa (`ACEPTADO` o `NO_ACEPTADO`), ir a `/gracias`. Ante `410`, ir a `/enlace-invalido`. Ante un error de red, mostrar un mensaje y permitir reintentar.

**2. `/gracias` — Agradecimiento** (diseño y texto: propuesta del responsable)
- Texto propuesto: título "¡Gracias por tu respuesta!" y cuerpo "Hemos registrado tus autorizaciones correctamente. Ya puedes cerrar esta ventana."
- Mismo header y estilo que la landing; ícono de confirmación.

**3. `/enlace-invalido`**
- Texto propuesto: "Este enlace ya no está disponible" y, según el motivo, "El enlace ha vencido" o "Ya registraste tus respuestas anteriormente".

### Hosting de la landing: Firebase Hosting (decisión)

- Firebase Hosting en el **mismo proyecto de Google Cloud** de Yamaha (la región del backend y la base de datos no afecta a Firebase Hosting, que sirve el sitio por CDN global).
- `firebase.json`: `public: "dist"` y `cleanUrls: true` para que `/gracias` y `/enlace-invalido` funcionen sin `.html`.
- Cabeceras de seguridad en `firebase.json` **(propuesta)**: `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` (evita filtrar el token `?t=` a sitios externos como la política de privacidad).
- Despliegue manual: `npm run build` + `firebase deploy --only hosting`.
- Dominio: se coordina con Yamaha, probablemente provisto desde **Hostinger** (⚠️ PENDIENTE-15). Se conecta como dominio personalizado de Firebase.

### Criterios de aceptación M6

- Se ve correctamente en anchos de 360 px, 768 px y 1280 px.
- Los flujos funcionan contra el backend local: válido → gracias; sin el check 1 → ENVIAR deshabilitado (v1.14); vencido; usado.
- Lighthouse ≥ 90 en Performance y Accessibility (móvil).

---

## M7 — Infraestructura en Google Cloud y despliegue manual

> La **región** la decide Yamaha (⚠️ PENDIENTE-09) y se usa en todos los recursos. Los accesos los provee Yamaha.

### Recursos

| Recurso | Configuración |
|---|---|
| APIs a habilitar | Cloud Run, Cloud SQL Admin, Secret Manager, Artifact Registry, Cloud Logging, Firebase Hosting |
| Cloud SQL | PostgreSQL 16; tier pequeño (por ejemplo `db-g1-small` o equivalente, a validar con Yamaha; los tiers de núcleo compartido requieren `--edition=ENTERPRISE`); backups automáticos activados; base `consents_db`. Dos usuarios: `consent_owner` (dueño del esquema, solo para migraciones) y `consent_app` (el de la aplicación, creado por SQL con solo `SELECT/INSERT/UPDATE/DELETE` sobre las tablas y `ALTER DEFAULT PRIVILEGES` para las tablas futuras). Los usuarios creados con `gcloud` reciben `cloudsqlsuperuser`, por eso el de la aplicación se crea por SQL |
| Secret Manager | `DATABASE_URL` (URL completa con el usuario `consent_app`, incluye la contraseña), `API_KEY`, `TWILIO_AUTH_TOKEN`, `KIZUNA_CALLBACK_AUTH_VALUE` (este último solo cuando PENDIENTE-13 defina la autenticación de KIZUNA). Se cargan por la entrada estándar (`--data-file=-`) y se montan con `:latest` |
| Artifact Registry | Repositorio Docker `consent-api` |
| Service Account | `consent-api-sa` con roles `Cloud SQL Client` y `Secret Manager Secret Accessor` |
| Cloud Run `consent-api` | `--min-instances=1`, `--no-cpu-throttling` (CPU siempre asignada, por M5), `--add-cloudsql-instances`, `--set-secrets`, ingreso público (lo usan KIZUNA y Twilio) |
| Firebase Hosting | Se agrega Firebase al **mismo proyecto de Google Cloud**; sitio `consent-landing`; dominio propio verificado con registros DNS en Hostinger; SSL automático |

### Imagen del backend (`Dockerfile`)

- Dos etapas: `python:3.12-slim` con uv (versión fija) instala solo las dependencias de producción de `uv.lock` (`uv sync --frozen --no-dev`); la imagen final, también `python:3.12-slim`, no lleva uv.
- Corre como usuario sin privilegios (`appuser`, uid 10001); el código queda de root y la aplicación no puede modificarlo.
- Incluye `alembic/` y `alembic.ini` (las migraciones pueden correrse desde la imagen). No incluye `.env`, tests, mocks, `scripts/`, `postman/` ni `deploy/` (`.dockerignore`).
- `uvicorn` escucha en `$PORT` (8080 por defecto), con `exec` para recibir el `SIGTERM` de Cloud Run, y con `--proxy-headers --forwarded-allow-ips '*'` para ver `https` detrás del proxy de Cloud Run (validación de la firma de Twilio).

### Variables de entorno de Cloud Run (`deploy/cloudrun.env.yaml`)

- Plantilla con **todas** las variables no secretas de la sección 9, para `--env-vars-file` (no `--set-env-vars`, que separa por comas y rompería `CORS_ALLOWED_ORIGINS` y `KIZUNA_CALLBACK_BACKOFF_SECONDS`). Los valores `<...>` se reemplazan antes de desplegar. Un test verifica que no falte ninguna variable y que no incluya secretos.
- Valores iniciales: `APP_ENV=production`, `API_KEY_ENABLED=true`, `TWILIO_SIGNATURE_VALIDATION_ENABLED=true`, `TWILIO_SEND_ENABLED=false` (hasta que la plantilla esté aprobada por Meta y exista `TWILIO_CONTENT_SID`; PENDIENTE-07 y 15), `KIZUNA_CALLBACK_ENABLED=false` (paso 5) y `DOCS_ENABLED=true` (valor por defecto; ⚠️ PENDIENTE-12).

### Pasos de despliegue manual (documentar en el `README.md` de cada repositorio)

1. `docker build --platform linux/amd64` y `docker push` de la imagen a Artifact Registry (o `gcloud builds submit`).
2. Ejecutar migraciones **antes** del deploy: Cloud SQL Auth Proxy local + `alembic upgrade head` con el usuario `consent_owner`.
3. `gcloud run deploy consent-api --image ... --region <REGION> --service-account consent-api-sa --min-instances=1 --no-cpu-throttling --add-cloudsql-instances <INSTANCE> --allow-unauthenticated --env-vars-file deploy/cloudrun.env.yaml --set-secrets ...`
4. Asignar a `TWILIO_STATUS_CALLBACK_URL` la URL de Cloud Run (`https://<servicio>/api/v1/webhooks/twilio/status`) y volver a desplegar. No se configura nada en la consola de Twilio: la API envía `status_callback` en cada mensaje y valida la firma contra esa URL.
5. Mantener `KIZUNA_CALLBACK_ENABLED=false` hasta tener la URL y la autenticación del endpoint real de KIZUNA (el payload ya está definido).
6. Landing: `npm run build` con las variables `PUBLIC_*` de Producción y `firebase deploy --only hosting`.
7. En Firebase Hosting, agregar el dominio personalizado, crear en Hostinger los registros DNS (TXT de verificación y A) que indique Firebase y esperar a que el SSL quede activo.
8. Ajustar `CORS_ALLOWED_ORIGINS` y `LANDING_BASE_URL` al dominio final.

### Criterios de aceptación M7

- `GET https://<cloud-run-url>/health` → 200.
- La landing carga por HTTPS en el dominio final.
- Ningún secreto queda en el código, en la imagen ni en variables de entorno en texto plano.

---

## M8 — Pruebas de punta a punta en Producción y entrega

1. Usar un **Dealer de prueba** (por ejemplo `DEALER-TEST`) y números de teléfono internos.
2. Casos:
   - Alta → WhatsApp → aceptación total → callback a KIZUNA.
   - Alta → envío con todos los checks desmarcados (RN-01; desde la v1.14 solo llamando directo a la API, la landing no lo permite) → verificar borrado lógico (`is_deleted = 1`, nombre nulo) y callback.
   - RN-04: reenvío del mismo `IdentifierId` → datos actualizados y WhatsApp con enlace nuevo; al responder, KIZUNA recibe otro callback con ese ID.
   - `IdentifierId` nuevo del mismo cliente y Dealer con un registro activo → registro y WhatsApp nuevos; cada respuesta llega a KIZUNA con su ID.
   - RN-03: mismo cliente con otro Dealer → registro y WhatsApp nuevos.
   - RN-05: nueva transacción del mismo cliente y Dealer tras un rechazo → registro y WhatsApp nuevos.
   - Enlace vencido (bajar temporalmente `LINK_TTL_HOURS`) y enlace usado.
   - Número inválido → error registrado.
   - Callback a KIZUNA caído → reintentos y estado `FALLIDO`.
3. **Eliminar los datos de prueba** antes de la salida en vivo (script SQL documentado).
4. Entregables: repositorios, `README.md` con instalación local y despliegue, colección **Postman** (endpoints de KIZUNA y públicos), Swagger exportado (`openapi.json`) para el equipo de KIZUNA y listado de variables de entorno.

---

## 9. Variables de entorno

### Backend

| Variable | Ejemplo / por defecto | Descripción |
|---|---|---|
| `APP_ENV` | `local` / `production` | |
| `LOG_LEVEL` | `INFO` | |
| `DOCS_ENABLED` | `true` | Swagger en `/docs` (⚠️ PENDIENTE-12) |
| `DATABASE_URL` | `postgresql+asyncpg://user:pass@host:5432/consents_db` | **URL completa, incluida la contraseña** (no hay una variable `DATABASE_PASSWORD` aparte). Es un secreto. En local se define en `.env`; en Cloud Run se monta desde Secret Manager y usa el socket de Cloud SQL (`postgresql+asyncpg://user:pass@/consents_db?host=/cloudsql/<INSTANCE>`) |
| `API_KEY_ENABLED` | `true` | `false` desactiva la validación (pruebas locales) |
| `API_KEY_HEADER` | `X-API-Key` | |
| `API_KEY` | *(secreto)* | Obligatoria si `API_KEY_ENABLED=true`: si está vacía, la aplicación no arranca |
| `CORS_ALLOWED_ORIGINS` | `https://consentimiento.dominio.com` | Lista separada por comas |
| `LINK_TTL_HOURS` | `168` | Vigencia del enlace en **horas** (1 semana) |
| `LANDING_BASE_URL` | `https://consentimiento.dominio.com` | Base del enlace enviado por WhatsApp |
| `PRIVACY_POLICY_URL` | ⚠️ PENDIENTE-14 | |
| `PRIVACY_POLICY_VERSION` | `v2` | Se guarda en la evidencia. `v1`: copia de la página oficial (v1.5); `v2`: aviso "Ficha de clientes" (v1.9) |
| `TWILIO_SEND_ENABLED` | `false` | Enciende o apaga el envío real de WhatsApp. Con `false` no se llama a Twilio: el envío solo se registra en el log y el mensaje queda como `queued` sin SID (desarrollo). Con `true` son obligatorias `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM` y `TWILIO_CONTENT_SID` |
| `TWILIO_ACCOUNT_SID` | | |
| `TWILIO_AUTH_TOKEN` | *(secreto)* | |
| `TWILIO_WHATSAPP_FROM` | `whatsapp:+1XXXXXXXXXX` | Número nuevo y exclusivo |
| `TWILIO_CONTENT_SID` | `HXxxxxxxxx` | Plantilla Call to Action aprobada (botón "Revisar autorizaciones") |
| `TWILIO_STATUS_CALLBACK_URL` | `https://<api>/api/v1/webhooks/twilio/status` | |
| `TWILIO_SIGNATURE_VALIDATION_ENABLED` | `true` | (propuesta) `false` apaga la validación de `X-Twilio-Signature` en el webhook (solo para local). Apagada, o encendida con `TWILIO_AUTH_TOKEN` vacío, la aplicación arranca con un `WARNING` |
| `TWILIO_TIMEOUT_SECONDS` | `10` | Timeout de cada envío a Twilio (el envío ocurre dentro de la transacción de `POST /api/v1/consents`) |
| `PHONE_COUNTRY_PREFIX` | `51` | Se antepone al enviar |
| `KIZUNA_CALLBACK_ENABLED` | `false` | Enciende o apaga el envío final a KIZUNA. Con `false` no sale ninguna petición |
| `KIZUNA_CALLBACK_URL` | `http://localhost:8081/ymdp_api/api/consent/consent-response` (local, mock) | Consent Response API de KIZUNA (`<base>/api/consent/consent-response`; v1.8) |
| `KIZUNA_CALLBACK_AUTH_HEADER` | `""` | Solo modo `header`; vacío en Producción (modo `oauth2`) |
| `KIZUNA_CALLBACK_AUTH_VALUE` | *(secreto)* | Solo modo `header` |
| `KIZUNA_CALLBACK_MAX_RETRIES` | `3` | Reintentos después del primer intento |
| `KIZUNA_CALLBACK_BACKOFF_SECONDS` | `5,30,120` | Espera antes de cada reintento |
| `KIZUNA_CALLBACK_TIMEOUT_SECONDS` | `10` | Límite de cada intento completo (y de cada pedido de token). En Google Cloud: `60` (v1.8, lectura acordada con KIZUNA) |
| `KIZUNA_CALLBACK_REPROCESS_AFTER_MINUTES` | `10` | Al arrancar se reenvían las notificaciones `PENDIENTE` sin reclamar y las que llevan más de N minutos sin intento (reclamo vencido) |
| `KIZUNA_TIMEZONE` | `America/Lima` | Zona horaria de las fechas hacia KIZUNA (`consentDateTime`, fechas de las consultas) y de `requestDateTime` sin offset |

Las variables de autenticación del callback (`KIZUNA_CALLBACK_AUTH_MODE`, `KIZUNA_OAUTH_*`) están en la sección 5 de `INTEGRACION_KIZUNA_OAUTH2.spec.md` y, desde la v1.8, en la sección 4 de `INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md` (`KIZUNA_OAUTH_GRANT_TYPE`, `KIZUNA_OAUTH_USERNAME` y el secreto `KIZUNA_OAUTH_PASSWORD`).

### Frontend (build)

| Variable | Descripción |
|---|---|
| `PUBLIC_API_BASE_URL` | URL base del backend (Cloud Run) |

`PUBLIC_PRIVACY_POLICY_URL` se usó hasta la v1.4; desde la v1.5 la landing muestra la política en un pop-up con su texto (M6).

---

## 10. Pendientes por confirmar

Los puntos resueltos se conservan con su ID para mantener la trazabilidad (detalle en la sección 11).

| ID | Tema | Pregunta | Mientras tanto |
|---|---|---|---|
| ~~PENDIENTE-05~~ | Dealer | **Resuelto el 05/11/2026:** KIZUNA envía `dealerCode` y `dealerName`; la landing muestra `dealerName` (hasta la v1.9: desde la v1.10 el check 3 está oculto) | — |
| PENDIENTE-07 | Texto final del mensaje | Yamaha lo cerrará antes de construir la plantilla en Twilio | Bloquea la creación de la plantilla |
| PENDIENTE-09 | Región de Google Cloud | La define Yamaha | Parámetro `<REGION>` en los comandos |
| PENDIENTE-10 | Teléfonos extranjeros | Con la regla de 9 dígitos sin prefijo, solo se soportan móviles de Perú. ¿Es correcto? | Se rechaza (422) lo que no tenga 9 dígitos |
| PENDIENTE-11 | Nombre visible del remitente | Nombre que verá el cliente en WhatsApp (el mockup muestra "YAMAHA***") | — |
| PENDIENTE-12 | Swagger en Producción | ¿Se deja `/docs` expuesto? | Controlado por `DOCS_ENABLED` |
| ~~PENDIENTE-13~~ | Callback a KIZUNA | **Resuelto el 21/11/2026 (v1.8)** por la documentación de KIZUNA: URL, autenticación (Token API, password grant), cuerpo y respuesta en `INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md`. Quedan abiertos allí las credenciales de UAT (PENDIENTE-35) y los valores de Producción de KIZUNA (PENDIENTE-38) | — |
| PENDIENTE-14 | Política de privacidad | URL y versión vigentes | Variables de entorno del backend; la landing muestra el aviso de privacidad "Ficha de clientes" del Word entregado el 29/11/2026 (M6, v1.9; antes, la copia del 17/11/2026 de la página oficial) con `PRIVACY_POLICY_VERSION=v2` |
| PENDIENTE-15 | Dominio de la landing | Dominio o subdominio final (probablemente provisto desde Hostinger). **Se requiere antes de crear la plantilla de WhatsApp**, porque el botón usa un dominio fijo | `LANDING_BASE_URL` y `CORS_ALLOWED_ORIGINS` configurables |
| PENDIENTE-16 | Expiración sin respuesta | Si el enlace vence sin respuesta, ¿se notifica algo a KIZUNA? | No se notifica; el estado queda `PENDIENTE` |

---

## 11. Registro de decisiones

| Fecha | Punto | Decisión |
|---|---|---|
| 26/10/2026 | PENDIENTE-01 · Check 1 vs mockup | **Prevalece RN-01**: el cliente puede enviar sin marcar los checks y así se registra su rechazo. |
| 26/10/2026 | PENDIENTE-02 · Alcance del borrado lógico | Solo se borra el **nombre** del cliente. Se agrega `is_deleted` (`SMALLINT`, 0/1, por defecto 0; 1 = borrado). La evidencia y los mensajes de WhatsApp no se tocan. |
| 26/10/2026 | PENDIENTE-03 · Nueva compra tras un rechazo | Se envía un **nuevo WhatsApp** y se crea un **nuevo registro** (RN-05). Documento + Dealer **no es único**; la **única PK es el ID de transacción**. |
| 26/10/2026 | PENDIENTE-06 · Formato del enlace en WhatsApp | **Botón** "Revisar autorizaciones" hacia la URL completa (plantilla Call to Action). |
| 26/10/2026 | PENDIENTE-07 · Texto del mensaje | Yamaha cerrará el texto final **antes** de construir la plantilla en Twilio. |
| 26/10/2026 | PENDIENTE-13 · Callback a KIZUNA | Mientras no exista el endpoint real, se envía a un **mock** y luego solo se ajustan la URL y los campos. Variable `KIZUNA_CALLBACK_ENABLED` para encender o apagar el envío. |
| 26/10/2026 | Arquitectura | **Landing, backend y base de datos** se despliegan en **Google Cloud**. |
| 26/10/2026 | Callback a KIZUNA | El backend notifica a KIZUNA con hasta **3 reintentos** y además expone un endpoint de **consulta a demanda**. |
| 26/10/2026 | Seguridad | API Key con variable `API_KEY_ENABLED` para apagarla en pruebas locales. |
| 26/10/2026 | Vigencia del enlace | Configurable en **horas** (`LINK_TTL_HOURS`), inicialmente **168** (1 semana). |
| 26/10/2026 | CI/CD | **No** incluido; despliegue **manual**. Los repositorios los crea el responsable. |
| 26/10/2026 | Reintentos de WhatsApp | Si el cliente no abre el enlace, **no** hay reenvíos (fuera de alcance). |
| 26/10/2026 | Normalización | Teléfono `XXXXXXXXX` (9 dígitos, sin prefijo de país). Nombres en MAYÚSCULAS, sin espacios dobles y conservando las tildes. |
| 26/10/2026 | Documentos de identidad | `DNI`, `RUC`, `CE`, `PASAPORTE`, `OTROS`. |
| 26/10/2026 | Información adicional | Campo JSON libre, hoy sin campos definidos. |
| 26/10/2026 | Página de agradecimiento | Diseño y texto: propuesta del responsable. |
| 26/10/2026 | PENDIENTE-02 · Teléfono tras el rechazo | El **teléfono se conserva** por trazabilidad. |
| 26/10/2026 | PENDIENTE-04 · Nueva transacción con registro activo | ~~Solo se **actualizan los datos** del registro existente (RN-04) y a KIZUNA se le envía la respuesta con el **ID de transacción anterior**.~~ **Reemplazada el 27/10/2026** (ver "RN-04 con un ID de transacción nuevo"). |
| 26/10/2026 | PENDIENTE-08 · Hosting de la landing | **Firebase Hosting**. |
| 26/10/2026 | PENDIENTE-17 · Nota del mockup | Prevalece RN-01: se **quita** la frase "* Autorización obligatoria para continuar". |
| 27/10/2026 | Health check | `GET /health` verifica también la base de datos y responde `{"status":"ok","database":"ok"}` (o `503` si la base no responde). |
| 27/10/2026 | Credenciales de la base de datos | Se elimina `DATABASE_PASSWORD`: la conexión usa solo `DATABASE_URL` con la **URL completa**. En el primer sprint se define en `.env` (desarrollo local); en Producción es un secreto de Secret Manager. |
| 27/10/2026 | `whatsapp_messages.to_phone` | Se amplía de `varchar(20)` a `varchar(30)`: el formato `whatsapp:+51XXXXXXXXX` ocupa 21 caracteres. |
| 27/10/2026 | Documentos alfanuméricos | En CE, PASAPORTE y OTROS, *alfanumérico* incluye la letra **Ñ** (A–Z, Ñ, 0–9; sin tildes). |
| 27/10/2026 | Errores de validación | Todos los mensajes del `422` se devuelven en español (también los de Pydantic) y sin el valor recibido. |
| 27/10/2026 | API Key sin configurar | Con `API_KEY_ENABLED=true` y `API_KEY` vacía, la aplicación **no arranca** (excepción al iniciar) y el despliegue falla. |
| 27/10/2026 | Respuestas 401 | Mensajes distintos: `"Falta la API Key"` (sin header) y `"API Key inválida"` (clave incorrecta). |
| 27/10/2026 | Comparación de la API Key | Exacta: no se recortan espacios ni se ignoran mayúsculas. |
| 27/10/2026 | Bloqueo en `POST /consents` | *Advisory locks* de PostgreSQL por `transaction_id` y por documento + Dealer (un bloqueo de fila no cubre el caso en que el registro aún no existe). |
| 27/10/2026 | `additional_info` en RN-04 | Si no se envía, se conserva el valor anterior; si se envía (incluso `null`), se reemplaza. |
| 27/10/2026 | Reenvío con otro documento o Dealer | Se conservan el documento y el Dealer del registro; solo se actualizan los datos del cliente y se registra un `WARNING`. |
| 27/10/2026 | Respuesta `409` | **Reemplazada el 29/11/2026 (v1.11, RN-04).** `{"detail", "transaction_id", "status", "is_deleted"}`. |
| 27/10/2026 | WhatsApp dentro de la transacción | El envío ocurre antes del commit, para que un reintento de KIZUNA tras un fallo genere un enlace nuevo. |
| 27/10/2026 | RN-04 con un ID de transacción nuevo | **Reemplazada el 29/11/2026 (v1.11, RN-04).** **Cambia la regla anterior.** El ID nuevo se registra como **copia vinculada** (`consents.source_transaction_id`) con las respuestas del registro principal, para que KIZUNA lo pueda consultar. Si el cliente aún no responde, la copia espera y recibe la respuesta del principal (M4). KIZUNA recibe una respuesta final por cada ID (M5). El índice único parcial pasa a `WHERE is_deleted = 0 AND source_transaction_id IS NULL` (migración `73cfe5a5377e`). |
| 27/10/2026 | Consultas (2.4) | Sin paginación. Fechas ISO 8601 UTC con `Z` y microsegundos. Lista vacía → `200 []`. |
| 27/10/2026 | Reenvío del ID de una copia vinculada | **Reemplazada el 29/11/2026 (v1.11, RN-04).** Solo se actualizan los datos del cliente de esa copia, no los del principal (paso 2 de la sección 2.3). |
| 27/10/2026 | `source_transaction_id` en las consultas | No se expone: la respuesta de la sección 2.4 es la misma para principales y copias. |
| 27/10/2026 | Copia vinculada que nace con respuesta | **Reemplazada el 29/11/2026 (v1.11, RN-04).** **También recibe su respuesta final a KIZUNA** (M5), aunque el cliente no vuelva a responder: KIZUNA recibe una respuesta por cada ID de transacción. |
| 27/10/2026 | Interruptor `TWILIO_SEND_ENABLED` | Por defecto `false`: en desarrollo no se envían WhatsApp reales. |
| 27/10/2026 | Configuración de Twilio incompleta | Con `TWILIO_SEND_ENABLED=true` y datos de Twilio faltantes o mal formados, la aplicación **no arranca** y el despliegue falla (mismo criterio que la API Key). |
| 27/10/2026 | `TWILIO_TIMEOUT_SECONDS` | Nueva variable (por defecto 10 s): un Twilio colgado no debe retener el bloqueo del cliente indefinidamente. |
| 27/10/2026 | `TWILIO_STATUS_CALLBACK_URL` vacía | La aplicación arranca con un `WARNING`; el mensaje se envía sin `status_callback`. |
| 27/10/2026 | Estados de Twilio al crear el mensaje | `accepted`, `sending` y `scheduled` se guardan como `queued`. Con el envío apagado, el mensaje queda `queued` sin SID. |
| 27/10/2026 | Errores HTTP en español | 400 (cuerpo ilegible), 404, 405, 500 y demás errores del framework se devuelven en español y en JSON; el 500 sin detalles internos. Los errores de SQL no incluyen parámetros. |
| 27/10/2026 | Entorno local | `docker compose up` levanta PostgreSQL y el mock de KIZUNA; la API corre en el host con `uv`. El perfil `api` del compose permite levantarla también en contenedor. |
| 27/10/2026 | Webhook de Twilio · orden de los estados | El estado de `whatsapp_messages` no retrocede (`queued` → `sent` → `delivered`/`failed`/`undelivered` → `read`); todos los callbacks se guardan como eventos. |
| 27/10/2026 | Webhook de Twilio · idempotencia | Un evento por mensaje y estado: UNIQUE (`message_id`, `status`) en `whatsapp_message_events` (migración `a43dda5e709f`). |
| 27/10/2026 | Webhook de Twilio · URL de la firma | Se valida contra `TWILIO_STATUS_CALLBACK_URL` y, como alternativa, contra la URL de la petición (detrás de Cloud Run la aplicación ve `http` interno). |
| 27/10/2026 | Webhook de Twilio · callbacks ignorados | `MessageSid` desconocido o estado no contemplado → `204` con `WARNING`. Sin `MessageSid`/`MessageStatus` → `422`. `accepted`/`sending`/`scheduled` se registran como `queued`. |
| 27/10/2026 | Webhook de Twilio · respuestas 403 | `"Falta la firma de Twilio"` (sin header) y `"Firma de Twilio inválida"`. |
| 27/10/2026 | Validación de firma apagada en Producción | Por ahora **no impide el arranque**: con `TWILIO_SIGNATURE_VALIDATION_ENABLED=false`, o encendida con `TWILIO_AUTH_TOKEN` vacío, solo se registra un `WARNING`, también con `APP_ENV=production`. |
| 27/10/2026 | M4 · Bloqueo del enlace | `SELECT ... FOR UPDATE` sobre el enlace **antes** de validar si está vencido o usado; luego sobre el registro principal. |
| 27/10/2026 | M4 · Enlace usado y vencido | Se informa `USED`. |
| 27/10/2026 | M4 · Body del envío | Los tres checks son obligatorios y booleanos estrictos de JSON; campos extra rechazados (`422`). |
| 27/10/2026 | M4 · Respuestas 404 y 410 | `"El enlace no existe"`; `410 {"detail", "link_status"}` con `"El enlace venció"` o `"El enlace ya fue utilizado"`. |
| 27/10/2026 | M4 · Respuestas en la evidencia | `consent_evidence.answers` guarda exactamente lo que envió el cliente, también el marketing en un rechazo (RN-01 se aplica en `consents`). |
| 27/10/2026 | M4 · IP de la evidencia | Se mantiene la **primera** IP de `X-Forwarded-For` (la nube de despliegue aún podría cambiar). Sin el header, la IP de la conexión; IP inválida → `null`. |
| 27/10/2026 | M4 · Política de privacidad sin configurar | `GET` devuelve `privacy_policy_url: null` y la evidencia guarda `""` (PENDIENTE-14). |
| 27/10/2026 | M4 · Notificación a KIZUNA | M4 crea las filas `PENDIENTE` (payload de `build_kizuna_payload()`) y dispara `dispatch_notifications()` después del commit; el envío HTTP es M5. |
| 27/10/2026 | M5 · Esperas entre reintentos | Si hay más reintentos que valores en `KIZUNA_CALLBACK_BACKOFF_SECONDS` se repite el último; sin valores, no hay espera. `Retry-After` no se usa. |
| 27/10/2026 | M5 · Timeout | `KIZUNA_CALLBACK_TIMEOUT_SECONDS` limita el intento completo. |
| 27/10/2026 | M5 · Respuestas 3xx | No se siguen; `FALLIDO` sin reintentar. |
| 27/10/2026 | M5 · `last_error` | Guarda el cuerpo de la respuesta truncado a 500 caracteres (no va al log); `null` tras un envío exitoso. |
| 27/10/2026 | M5 · Configuración al arrancar | Con `KIZUNA_CALLBACK_ENABLED=true` y sin URL, o con el header de autenticación sin su valor, la aplicación no arranca (`KizunaConfigurationError`). Apagado → `WARNING`. |
| 27/10/2026 | M5 · Payload y URL | Se fijan al crear la notificación. Las notificaciones de un mismo envío se envían en paralelo. |
| 27/10/2026 | M5 · Reproceso al arrancar | Nueva variable `KIZUNA_CALLBACK_REPROCESS_AFTER_MINUTES` (10). Al arrancar con el envío encendido se envían **todas** las `PENDIENTE` sin reclamar (antiguas y recientes, también las acumuladas con el envío apagado) y las de reclamo vencido. |
| 27/10/2026 | M5 · Reclamo con SKIP LOCKED | Cada notificación se reclama con `SELECT ... FOR UPDATE SKIP LOCKED` (`kizuna_notifications.claimed_at`, migración `94fef8d63ecf`) para que dos instancias no la envíen dos veces. |
| 27/10/2026 | M5 · `transaction_id` en RN-04 | **Reemplazada el 29/11/2026 (v1.11, RN-04).** Se mantiene la regla del 27/10 ("RN-04 con un ID de transacción nuevo"): cada ID (principal y copias) se notifica con **su propio** `transaction_id`. |
| 27/10/2026 | M7 · Imagen | `Dockerfile` en dos etapas (uv solo en la de construcción), usuario sin privilegios, `uvicorn` en `$PORT` con `--proxy-headers --forwarded-allow-ips '*'` para ver `https` detrás de Cloud Run. |
| 27/10/2026 | M7 · Variables no secretas | Se pasan con `--env-vars-file deploy/cloudrun.env.yaml` en lugar de `--set-env-vars` (hay valores con comas). Plantilla inicial con `TWILIO_SEND_ENABLED=false`, `KIZUNA_CALLBACK_ENABLED=false` y `DOCS_ENABLED=true` (PENDIENTE-12). |
| 27/10/2026 | M7 · Usuarios de base de datos | `consent_owner` corre las migraciones; `consent_app` (creado por SQL, solo DML) es el de la aplicación, porque los usuarios creados con `gcloud` reciben `cloudsqlsuperuser`. |
| 27/10/2026 | M7 · Secretos | `KIZUNA_CALLBACK_AUTH_VALUE` queda fuera de `--set-secrets` hasta que PENDIENTE-13 defina la autenticación de KIZUNA. Los secretos se montan con `:latest`. |
| 27/10/2026 | M7 · Tier de Cloud SQL | `db-g1-small` requiere `--edition=ENTERPRISE` (Enterprise Plus no ofrece tiers de núcleo compartido); el tier sigue a validar con Yamaha. |
| 05/11/2026 | Contrato de KIZUNA · entrada | `POST /api/v1/consents` recibe `{"_request": {IdentifierId, customerId, customerName, customerPhone, customerEmail, dealerName, dealerCode, requestDateTime}}` (+ `additionalInfo` opcional). Se elimina `document_type`: el cliente se identifica solo por `customerId` (alfanumérico, máximo 20) + `dealerCode`. Migración `b7c2d9e41f60`. Reemplaza la decisión "Documentos de identidad" del 26/10. |
| 05/11/2026 | Campos opcionales | `customerEmail` opcional y nunca rechaza (inválido → `null`). `requestDateTime` opcional con cualquier offset (sin él, la hora del sistema; sin offset, hora de Lima). `dealerName` opcional. `additionalInfo` se mantiene opcional. |
| 05/11/2026 | PENDIENTE-05 · Dealer | KIZUNA envía código (`dealerCode`, clave de RN-03/04/05) y nombre (`dealerName`). La landing muestra `dealerName` en el check 3. |
| 05/11/2026 | Contrato de KIZUNA · callback | Payload `{IdentifierId, customerId, dealerCode, consentDateTime, personalDataConsent, marketingConsentYMDP, marketingConsentDEALER}`, con `consentDateTime` en hora de Lima. Sin respuesta definida por KIZUNA: se espera `200` (éxito = `2xx`). Siguen pendientes URL y autenticación (PENDIENTE-13). |
| 05/11/2026 | Checks nulos | Un check en `null` se registra como `false` en `consents` y se envía `false` a KIZUNA. En RN-01 el marketing pasa a `false` (antes `null`). La evidencia guarda lo recibido. |
| 05/11/2026 | Estilo de la API | Todos los endpoints (KIZUNA y públicos) usan los nombres de KIZUNA en camelCase en requests, query, rutas y respuestas (`IdentifierId`, `customerId`, `dealerCode`, `affectedIdentifierId`, `isDeleted`, `linkStatus`, `privacyPolicyUrl`, `dealerName`, `errorCode`...). Las fechas de las respuestas van con el offset de `KIZUNA_TIMEZONE` (nueva variable). El webhook de Twilio no cambia (formato de Twilio). |
| 15/11/2026 | Ampliación · BackOffice | Los paneles de administración del BackOffice (login, usuarios, roles, Gestión de Dealers, bitácora) se especifican en `requerimientos/BACKOFFICE_DEALERS.spec.md` (v1.1), que amplía este documento sin modificar sus contratos (KIZUNA, landing, webhook de Twilio). Para el BackOffice manda ese documento; para todo lo demás, este. |
| 17/11/2026 | M6 · Política de privacidad en un pop-up (v1.5) | Cada "política de privacidad" abre un pop-up en la misma página con el texto copiado tal cual de la página oficial de Yamaha (17/11/2026; no se puede incrustar por `X-Frame-Options: SAMEORIGIN`). Aceptar marca el check de ese enlace; Cancelar y Escape lo desmarcan. Reemplaza la decisión del 27/10/2026 (pestaña nueva). La landing deja de usar `PUBLIC_PRIVACY_POLICY_URL` y el `privacyPolicyUrl` del `GET` (que la API sigue devolviendo); la evidencia sigue guardando `PRIVACY_POLICY_URL`. |
| 18/11/2026 | Autenticación con KIZUNA (v1.6) | OAuth 2.0 client credentials en ambos sentidos, especificado en `requerimientos/INTEGRACION_KIZUNA_OAUTH2.spec.md` (v1.1). Entrada: Apigee emite y valida los tokens de KIZUNA y llama a la API con la API Key de §2.1. Salida: la API obtiene el token del Entra ID de KIZUNA. No cambia el contrato de datos v1.4. Para la autenticación entre KIZUNA y la API manda ese documento; para todo lo demás, este. |
| 19/11/2026 | Entrada de KIZUNA (v1.7) | Apigee se descarta por costo. La entrada usa Cloud Run IAM + cuenta de servicio (`requerimientos/INTEGRACION_KIZUNA_CLOUD_RUN_IAM.spec.md`): la misma imagen en dos servicios de Cloud Run (público y privado para KIZUNA). La salida sigue en `INTEGRACION_KIZUNA_OAUTH2.spec.md`. No cambia el contrato de datos v1.4 |
| 21/11/2026 | Salida hacia KIZUNA (v1.8) | KIZUNA documentó su Token API (OAuth 2.0 password grant) y su Consent Response API (`kizuna_docs/`). El callback de M5 cambia dos nombres (`identifierId`, `marketingConsentDealer`), interpreta la respuesta de KIZUNA (`kizuna_notifications.kizuna_status`) y se autentica con el Token API. `POST /api/v1/consents` acepta también `identifierId` (las respuestas siguen con `IdentifierId`). Especificado en `requerimientos/INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md`, que manda para el callback y su autenticación. Resuelve PENDIENTE-13 |
| 29/11/2026 | M6 · Texto de la política de privacidad (v1.9) | El pop-up muestra, tal cual (con sus erratas), el aviso de privacidad "Ficha de clientes" que entregó el responsable en Word, en lugar de la copia de la página oficial de Yamaha. El pop-up sigue titulándose "Políticas de Privacidad" y el título del Word va como primera línea. Sus dos tablas de terceros se apilan en móvil. Sin enlaces salvo el correo. `PRIVACY_POLICY_VERSION` pasa a `v2` para que la evidencia distinga el texto que vio el cliente. No cambian el comportamiento del pop-up, los textos de los checks ni la API. |
| 29/11/2026 | M6 · Checks de la landing (v1.10) | Se muestran solo dos checks con textos nuevos (ver M6): el 1 ("Declaro haber leído el presente aviso de privacidad…", con "finalidades necesarias" en plural) y el 2 ("Acepto el tratamiento de mis datos personales para recibir beneficios exclusivos…"). Solo "aviso de privacidad" del check 1 abre el pop-up (negrita, azul y subrayado); Aceptar/Cancelar actúan sobre el check 1. El check 3 (marketing del Dealer) se oculta y la landing envía siempre `marketingConsentDEALER: false`; `dealerName` ya no se muestra. La intro dice "revisa el aviso de privacidad". Yamaha confirmó que, por ahora, el consentimiento de marketing del Dealer irá siempre en `false`. No cambian la API, el contrato con KIZUNA ni RN-01. |
| 29/11/2026 | RN-04 · Cada solicitud sigue el flujo completo (v1.11) | Pedido del responsable: el servicio lo consume KIZUNA y, si reenvía, el cliente debe recibir el WhatsApp y KIZUNA la respuesta final, aunque el `customerId` ya haya respondido. Un `IdentifierId` nuevo crea siempre registro, enlace y WhatsApp (`201`); los registros anteriores del cliente + Dealer no se tocan y sus enlaces siguen vigentes. El reenvío del mismo `IdentifierId` (`200 UPDATED`, `whatsapp` con su estado) actualiza los datos y envía un enlace nuevo: un `ACEPTADO` conserva su respuesta hasta la nueva, un `NO_ACEPTADO` se reactiva como `PENDIENTE` (sin `409`); los enlaces anteriores sirven hasta que el cliente responda con uno (los demás quedan usados). La última respuesta reemplaza a la anterior; sus notificaciones sin enviar pasan a `FALLIDO` ("Reemplazada por una respuesta más reciente"). Se quitan las copias vinculadas (las existentes quedan como histórico) y el índice único de cliente + Dealer (migración `c3d8e1f0a9b2`). |
| 30/11/2026 | M6 · Check 2 depende del check 1 (v1.12) | Pedido del responsable: el check 2 (marketing de Yamaha) solo se puede marcar si el check 1 (aviso de privacidad) está marcado. Sin el check 1, el check 2 queda desmarcado y deshabilitado (solo atenuado, sin texto nuevo); desmarcar el check 1, también con Cancelar o Escape del pop-up, lo desmarca y deshabilita. ENVIAR sigue siempre habilitado (RN-01). Solo cambia la landing: la API, el contrato con KIZUNA y el callback no cambian. |
| 03/12/2026 | M6 · Logo de Yamaha en el header (v1.13) | Pedido del responsable: el header de todas las páginas de la landing muestra el logo oficial de Yamaha (emblema, "YAMAHA" y "Revs Your Heart") en lugar del texto "YAMAHA", con su fondo gris claro vuelto transparente, 40 px de alto en móvil y 48 px desde 640 px. Solo cambia la landing: la API, el contrato con KIZUNA y el callback no cambian. |
| 22/12/2026 | M6 · Bienvenida y check 1 obligatorio (v1.14) | Pedido del responsable: título "¡Bienvenido a Yamaha!" en la parte superior del formulario, y check 1 obligatorio: ENVIAR nace deshabilitado y solo se habilita con el check 1 marcado. Reemplaza en la landing las decisiones de PENDIENTE-01 y del "ENVIAR siempre habilitado"; la landing ya no genera `NO_ACEPTADO` (Yamaha pidió el cambio y confirmó que está de acuerdo con perder el rechazo explícito). El botón conserva su texto, ENVIAR. Solo cambia la landing: la API, el contrato con KIZUNA y el callback no cambian. |
