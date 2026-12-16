# Nexcell - Sistema de Gestión con IA

Sistema integral de escritorio para la gestión de inventario, ventas y administración, potenciado por un agente de Inteligencia Artificial que procesa consultas en lenguaje natural en tiempo real.

El ecosistema está dividido en una arquitectura de microservicios, separando la interfaz gráfica y persistencia relacional del procesamiento de lenguaje natural.

## Tecnologías y Arquitectura

- **Frontend y Core Backend:** Java (Swing, FlatLaf)
- **Persistencia y ORM:** JPA / Hibernate
- **Base de Datos:** MySQL
- **Microservicio IA:** Python, FastAPI, Uvicorn
- **Modelo de Inferencia:** Groq API (LLMs, con Function Calling)

```
App de escritorio (Java)  --HTTP + X-API-Key-->  API de IA (FastAPI)  -->  Groq (LLM)
                                                        |
                                                        +-->  MySQL (consultas del negocio)
```

## Estructura del Proyecto

- `/Nexcell-Escritorio`: Cliente nativo desarrollado en Java. Contiene la lógica de negocio, controladores, vistas e integración con la base de datos. El chat con el asistente es `vista/AsistenteUI.java` y se conecta a la API mediante `utilidades/AsistenteClient.java`.
- `/nexcell-ai-api`: Microservicio RESTful en Python que expone el endpoint HTTP (`POST /api/v1/chat`) para conectar el cliente de escritorio con el modelo de lenguaje de Groq.

## Autenticación: tenants y API keys

La API no tiene usuarios: cada cliente es un **tenant**, definido en `nexcell-ai-api/config/tenants/*.yaml`.

| Tenant | Para qué | Herramientas |
|---|---|---|
| `nexcell` | Uso general / integraciones | Consultas y también crear clientes y ventas |
| `escritorio` | App de escritorio Java | **Solo consultas** (mínimo privilegio) |

Cada tenant tiene su propia API key. La key **nunca se guarda en el servidor**: el servidor guarda solo su hash SHA-256 y compara el hash de lo que llega en el header `X-API-Key`.

| Dónde | Variable | Qué va |
|---|---|---|
| Servidor (`.env`) | `NEXCELL_API_KEY_HASH`, `NEXCELL_ESCRITORIO_API_KEY_HASH` | el **hash** (64 caracteres hexadecimales) |
| Cliente Java (entorno) | `NEXCELL_AI_API_KEY` | la **key original** (`nxc_...`) |

Si falta la variable de algún tenant, la API **no arranca** (y lo dice en el log). Dos tenants no pueden compartir la misma key.

### Generar una key nueva

```
cd nexcell-ai-api
python -m nexcell_ai.keygen
```

Imprime la key (`nxc_...`, se muestra una sola vez: guardala en un gestor de contraseñas) y el hash para el `.env`. Cada tenant necesita su propio par; el nombre de la variable del hash está en el campo `api_key_hash_env` de su `.yaml`.

## Cómo ejecutar el proyecto

### 1. Configurar el `.env`

```
cd nexcell-ai-api
copy .env.example .env
```

Completá como mínimo:

```
GROQ_API_KEY=gsk_...
DB_PASS=tu_password
NEXCELL_API_KEY_HASH=<hash del tenant nexcell>
NEXCELL_ESCRITORIO_API_KEY_HASH=<hash del tenant escritorio>
```

Reglas del `.env`: los comentarios van con `#` (no `//`), sin espacios alrededor del `=`, sin comillas, y el hash debe ser solo el hash (no la key `nxc_...`). **Nunca lo subas a git.**

### 2. Base de datos

Con Docker, solo MySQL (publicado en el puerto **3308** del host):

```
docker compose -f docker-compose.simple.yml up -d db
```

Esperá a que `docker ps` muestre `nexcell-mysql` como `healthy` (la primera vez carga `backup.sql` y `procedimientos.sql`). Si el puerto 3308 está ocupado, cambialo en `docker-compose.simple.yml` y en `start-api-local.ps1`.

### 3. Levantar la API de IA

**Local (desarrollo)**, con el venv activado:

```
cd nexcell-ai-api
pip install -r requirements.txt
.\start-api-local.ps1
```

El script carga el `.env`, apunta la base a `localhost:3308` y arranca uvicorn con recarga automática. Si PowerShell bloquea el script: `powershell -ExecutionPolicy Bypass -File .\start-api-local.ps1`.

**Todo en Docker** (MySQL + n8n + API, MySQL en el puerto 3306):

```
cd nexcell-ai-api
docker compose up --build
```

Al arrancar bien, el log muestra `Tenants cargados: 2` y `Health check BD: OK`.

### 4. Probar la API sin la app

```
curl.exe http://127.0.0.1:8000/api/v1/health

$k = "nxc_TU_KEY"
curl.exe -i -X POST http://127.0.0.1:8000/api/v1/chat -H "Content-Type: application/json" -H "X-API-Key: $k" -d '{\"mensaje\":\"hola\"}'
```

Documentación interactiva: `http://localhost:8000/docs`.

### 5. Iniciar el Sistema Principal

1. Abrí `/Nexcell-Escritorio` en tu IDE (ej. IntelliJ IDEA) y sincronizá las dependencias de Maven.
2. Configurá `META-INF/persistence.xml` con los datos de tu MySQL (puerto, usuario y contraseña).
3. En la configuración de ejecución de `Main` agregá las variables de entorno:
   ```
   NEXCELL_AI_API_KEY=nxc_key_del_tenant_escritorio
   NEXCELL_AI_API_URL=http://127.0.0.1:8000
   ```
   (`NEXCELL_AI_API_URL` es opcional; por defecto es `http://localhost:8000`.)
4. Ejecutá `Main.java`, iniciá sesión y usá el botón **Asistente**.

Si IntelliJ ya estaba abierto cuando creaste las variables a nivel Windows, cerralo y abrilo de nuevo.

## Solución de problemas

| Síntoma | Causa probable |
|---|---|
| La API no arranca: `falta la variable de entorno ..._API_KEY_HASH` | Falta el hash de un tenant en el `.env`, o el nombre no coincide con `api_key_hash_env` del `.yaml` |
| `debe ser un hash SHA-256 (64 caracteres)` | Pegaste la key en vez del hash, o hay espacios/comillas |
| `unexpected character "/" in variable name` (Docker) | Comentario con `//` en el `.env`; usar `#` |
| `ports are not available: 3307` | Otro proceso usa el puerto; usar el 3308 o liberar el otro |
| `Health check BD: FAIL` | MySQL apagado, `DB_PORT` o `DB_PASS` incorrectos |
| `401 API key inválida` | La key del cliente no corresponde al hash cargado en el servidor |
| `429` | Se superó el límite de pedidos del tenant |
| Error 500 en `/chat` | Revisá el log de la API: suele ser `GROQ_API_KEY` o el modelo (`LLM_MODEL`) |
| El chat dice que falta `NEXCELL_AI_API_KEY` | La app Java no recibe la variable de entorno (revisar la configuración de ejecución) |
| El chat dice que no se puede conectar | La API está apagada o la URL/puerto es otro |

Los errores HTTP detallados que recibe el cliente Java se imprimen en la consola con el prefijo `[Asistente]`.

## Tests

```
cd nexcell-ai-api
pip install -r requirements-dev.txt
pytest
```

Las evaluaciones del chatbot están en `nexcell-ai-api/evals/` (ver su `README.md`).

## Seguridad

- No subir `.env`, claves de Groq ni contraseñas. Si una clave llegó a subirse al historial de git, revocarla y generar otra.
- Las API keys se guardan solo como hash; no se pueden recuperar. Si se pierde una, generar una nueva con `keygen`.
- El tenant `escritorio` solo puede consultar datos; crear clientes y ventas se hace desde las pantallas de la aplicación.
