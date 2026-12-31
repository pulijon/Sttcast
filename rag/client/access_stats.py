"""
Registro y estadísticas de accesos a cada parte del cliente RAG.

Un middleware clasifica las peticiones atendidas con éxito y las deja en una
cola; una tarea en segundo plano las guarda en rag_access_events. Si la base de
datos falla o la cola se llena, se pierde el registro pero la web no se resiente.

Solo se registran rutas conocidas. Nunca se guarda la ruta completa, porque
algunas direcciones contienen claves (/pgv/...).

Variables de entorno:
    ACCESS_STATS_ENABLED         "false" desactiva el registro (por defecto, activo)
    ACCESS_STATS_RETENTION_DAYS  Días que se conserva el detalle (por defecto, 365)
    ACCESS_STATS_TZ              Zona horaria de los días (por defecto, Europe/Madrid)
"""

import asyncio
import ipaddress
import logging
import os
import re
import time
from datetime import timedelta
from typing import NamedTuple, Optional

logger = logging.getLogger(__name__)

ENABLED = os.getenv("ACCESS_STATS_ENABLED", "true").lower() != "false"
RETENTION_DAYS = int(os.getenv("ACCESS_STATS_RETENTION_DAYS", "365"))
TIMEZONE = os.getenv("ACCESS_STATS_TZ", "Europe/Madrid")

QUEUE_SIZE = 1000
CLEANUP_INTERVAL = 24 * 3600
MAX_DETAIL = 300
MAX_USER_AGENT = 400

SECTIONS = {
    "home": "Portada",
    "topics_open": "Consulta por temas: apertura",
    "ask": "Consulta por temas: pregunta enviada",
    "speakers_open": "Intervinientes: apertura",
    "speakers": "Intervinientes: análisis",
    "faq": "Consultas destacadas",
    "savedquery": "Consulta guardada o compartida",
    "map": "Mapa de consultas",
    "geo": "Consultas por país o ciudad",
    "transcript": "Transcripciones y documentos",
    "audio": "Audios",
    "vote": "Votos",
}
# Se abren en el navegador sin llamar al servidor: las comunica client_rag.js
CLIENT_SECTIONS = {"topics_open", "speakers_open"}
# Secciones cuyo detalle interesa ver en la lista de contenidos
CONTENT_SECTIONS = ["transcript", "audio", "savedquery"]

EXACT_ROUTES = {
    ("GET", "/"): "home",
    ("POST", "/api/ask"): "ask",
    ("POST", "/api/speaker_stats"): "speakers",
    ("GET", "/api/faq"): "faq",
    ("GET", "/queries/map"): "map",
}
PREFIX_ROUTES = [
    ("GET", "/savedquery/", "savedquery"),
    ("GET", "/api/savedquery/", "savedquery"),
    ("GET", "/queries/country/", "geo"),
    ("GET", "/queries/city/", "geo"),
    ("POST", "/api/vote/", "vote"),
]
AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".m4a")
DOCUMENT_EXTENSIONS = (".html", ".pdf", ".srt", ".vtt")

# Clientes automáticos que se declaran como tales. CUBOT es una marca de móviles.
BOT_RE = re.compile(
    r"(?<!cu)bot(?![a-z])|crawl|spider|scrap|slurp|externalhit|externalagent|headless"
    r"|python|curl|wget|libwww|axios|node-fetch|go-http-client|okhttp|scan|monitor"
    r"|preview|chatgpt-user|^mozilla/5\.0$|^-?$",
    re.IGNORECASE,
)


class Access(NamedTuple):
    section: str
    detail: Optional[str] = None
    once_a_day: bool = False  # un solo registro por visitante, contenido y día


def clean(text, limit):
    """Texto seguro para PostgreSQL, que no admite el carácter nulo."""
    return text.replace("\x00", "")[:limit]


def classify_request(method: str, path: str) -> Optional[Access]:
    """Parte de la aplicación a la que corresponde una petición, si interesa."""
    section = EXACT_ROUTES.get((method, path))
    if section:
        return Access(section)

    for route_method, prefix, section in PREFIX_ROUTES:
        if method == route_method and path.startswith(prefix):
            return Access(section, clean(path[len(prefix):], MAX_DETAIL) or None)

    if method == "GET" and path.startswith("/transcripts/"):
        detail = clean(path[len("/transcripts/"):], MAX_DETAIL)
        name = detail.lower()
        # Los reproductores y visores piden cada fichero en muchos trozos
        if name.endswith(AUDIO_EXTENSIONS):
            return Access("audio", detail, once_a_day=True)
        if name.endswith(DOCUMENT_EXTENSIONS):
            return Access("transcript", detail, once_a_day=not name.endswith(".html"))
    return None


def is_bot(user_agent: Optional[str]) -> bool:
    return bool(BOT_RE.search((user_agent or "").strip()))


def valid_ip(ip: Optional[str]) -> Optional[str]:
    """X-Forwarded-For lo puede escribir el cliente: solo se aceptan IP."""
    try:
        return str(ipaddress.ip_address((ip or "").strip()))
    except ValueError:
        return None


async def create_table(conn):
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS rag_access_events (
            id BIGSERIAL PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            podcast_name VARCHAR(255),
            section VARCHAR(40) NOT NULL,
            detail TEXT,
            ip VARCHAR(45),
            user_agent TEXT NOT NULL DEFAULT '',
            country VARCHAR(100),
            city VARCHAR(100),
            is_bot BOOLEAN NOT NULL DEFAULT FALSE
        );
    """)
    await conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_access_events_created_at
        ON rag_access_events(created_at);
    """)


async def insert_event(conn, event: dict) -> bool:
    """Guarda un acceso. Devuelve False si se descarta.

    Se descartan las repeticiones del mismo día, cuando no deben contar, y las
    consultas guardadas que no existen, porque su página responde 200 igualmente.
    """
    result = await conn.execute(
        """
        INSERT INTO rag_access_events
            (podcast_name, section, detail, ip, user_agent, country, city, is_bot)
        SELECT $1::varchar, $2::varchar, $3::text, $4::varchar, $5::text,
               $6::varchar, $7::varchar, $8::boolean
        WHERE ($2::varchar <> 'savedquery'
               OR EXISTS (SELECT 1 FROM rag_queries WHERE uuid::text = lower($3::text)))
          AND (NOT $9::boolean OR NOT EXISTS (
            SELECT 1 FROM rag_access_events
            WHERE created_at >= date_trunc('day', NOW() AT TIME ZONE $10::text)
                                AT TIME ZONE $10::text
              AND podcast_name IS NOT DISTINCT FROM $1::varchar
              AND section = $2::varchar AND detail = $3::text
              AND ip IS NOT DISTINCT FROM $4::varchar AND user_agent = $5::text
        ))
        """,
        event["podcast_name"], event["section"], event["detail"], event["ip"],
        event["user_agent"], event["country"], event["city"], event["is_bot"],
        event["once_a_day"], TIMEZONE,
    )
    return result.endswith(" 1")


async def delete_old_events(conn, days: int = RETENTION_DAYS) -> int:
    result = await conn.execute(
        "DELETE FROM rag_access_events WHERE created_at < NOW() - $1::interval",
        timedelta(days=days),
    )
    return int(result.split()[-1])


async def get_stats(conn, podcast_name: Optional[str], days: int, include_bots: bool) -> dict:
    """Resumen de los últimos `days` días naturales, incluido el de hoy."""
    # Un visitante es una combinación de IP y navegador
    base = """
        WITH ev AS (
            SELECT *, (created_at AT TIME ZONE $3::text)::date AS day,
                   COALESCE(ip, '') || '|' || user_agent AS visitor
            FROM rag_access_events
            WHERE created_at >= (date_trunc('day', NOW() AT TIME ZONE $3::text)
                                 - ($2::int - 1) * INTERVAL '1 day') AT TIME ZONE $3::text
              AND podcast_name IS NOT DISTINCT FROM $1::varchar
        ), sel AS (SELECT * FROM ev WHERE $4::boolean OR NOT is_bot)
    """
    args = (podcast_name, days, TIMEZONE, include_bots)

    async def rows(sql, *extra):
        return [dict(r) for r in await conn.fetch(base + sql, *args, *extra)]

    totals = (await rows("""
        SELECT (SELECT COUNT(*) FROM sel) AS accesses,
               (SELECT COUNT(DISTINCT visitor) FROM sel) AS visitors,
               (SELECT COUNT(*) FROM (SELECT 1 FROM sel GROUP BY visitor
                                      HAVING COUNT(DISTINCT day) > 1) r) AS returning,
               (SELECT COUNT(*) FROM ev WHERE is_bot) AS bot_accesses
    """))[0]
    sections = {r["section"]: r for r in await rows("""
        SELECT section, COUNT(*) AS accesses, COUNT(DISTINCT visitor) AS visitors
        FROM sel GROUP BY section
    """)}
    daily = await rows("""
        SELECT d::date AS day, COUNT(sel.id) AS accesses,
               COUNT(DISTINCT sel.visitor) AS visitors
        FROM generate_series((NOW() AT TIME ZONE $3::text)::date - ($2::int - 1),
                             (NOW() AT TIME ZONE $3::text)::date, INTERVAL '1 day') d
        LEFT JOIN sel ON sel.day = d::date
        GROUP BY d ORDER BY d
    """)
    countries = await rows("""
        SELECT COALESCE(country, 'Desconocido') AS country, COUNT(*) AS accesses,
               COUNT(DISTINCT visitor) AS visitors
        FROM sel GROUP BY 1 ORDER BY accesses DESC, country LIMIT 15
    """)
    contents = await rows("""
        SELECT c.*, q.query_text FROM (
            SELECT section, detail, COUNT(*) AS accesses, COUNT(DISTINCT visitor) AS visitors
            FROM sel WHERE section = ANY($5::text[]) AND detail IS NOT NULL
            GROUP BY section, detail ORDER BY accesses DESC, detail LIMIT 20
        ) c LEFT JOIN rag_queries q ON c.section = 'savedquery' AND q.uuid::text = lower(c.detail)
        ORDER BY c.accesses DESC, c.detail
    """, CONTENT_SECTIONS)
    ips = await rows("""
        SELECT ip, MAX(country) AS country, MAX(city) AS city, COUNT(*) AS accesses,
               COUNT(DISTINCT day) AS days,
               to_char(MAX(created_at) AT TIME ZONE $3::text, 'YYYY-MM-DD HH24:MI') AS last_access
        FROM sel WHERE ip IS NOT NULL
        GROUP BY ip ORDER BY accesses DESC, ip LIMIT 20
    """)
    recent = await rows("""
        SELECT to_char(created_at AT TIME ZONE $3::text, 'YYYY-MM-DD HH24:MI') AS time,
               section, detail, ip, country, city, is_bot
        FROM sel ORDER BY id DESC LIMIT 50
    """)

    for row in daily:
        row["day"] = row["day"].isoformat()
    for row in recent:
        row["label"] = SECTIONS.get(row["section"], row["section"])
    for row in contents:
        row["label"] = SECTIONS[row["section"]]
    return {
        "days": days,
        "timezone": TIMEZONE,
        "retention_days": RETENTION_DAYS,
        "totals": totals,
        "sections": [
            {
                "section": key,
                "label": label,
                "accesses": sections.get(key, {}).get("accesses", 0),
                "visitors": sections.get(key, {}).get("visitors", 0),
            }
            for key, label in SECTIONS.items()
        ],
        "daily": daily,
        "countries": countries,
        "contents": contents,
        "ips": ips,
        "recent": recent,
    }


class AccessRecorder:
    """Cola de accesos y tarea que los guarda."""

    def __init__(self, database, geo_lookup):
        self.database = database
        self.geo_lookup = geo_lookup
        self.podcast_name = None
        self.queue = None
        self.task = None

    async def start(self, podcast_name: Optional[str]):
        if not ENABLED or not self.database or not self.database.is_available:
            return
        self.podcast_name = podcast_name
        try:
            async with self.database.get_connection() as conn:
                if conn is None:
                    return
                await create_table(conn)
        except Exception as e:
            logger.error(f"No se registrarán los accesos: {e}")
            return
        self.queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self.task = asyncio.create_task(self._run())
        logger.info("Registro de accesos activo")

    async def stop(self):
        if not self.task:
            return
        try:
            await asyncio.wait_for(self.queue.join(), timeout=5)
        except asyncio.TimeoutError:
            logger.warning("Quedaron accesos sin guardar al parar")
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.task = self.queue = None

    def record(self, access: Access, ip: Optional[str], user_agent: Optional[str]):
        """Encola un acceso sin esperar."""
        if self.queue is None:
            return
        try:
            self.queue.put_nowait((access, ip, user_agent))
        except asyncio.QueueFull:
            logger.warning("Cola de accesos llena: se descarta un registro")

    async def _run(self):
        next_cleanup = 0.0
        while True:
            if time.monotonic() >= next_cleanup:
                next_cleanup = time.monotonic() + CLEANUP_INTERVAL
                await self._cleanup()
            try:
                item = await asyncio.wait_for(
                    self.queue.get(), timeout=max(1.0, next_cleanup - time.monotonic())
                )
            except asyncio.TimeoutError:
                continue
            try:
                await self._save(*item)
            except Exception as e:
                logger.error(f"Error al guardar un acceso: {e}")
            finally:
                self.queue.task_done()

    async def _cleanup(self):
        try:
            async with self.database.get_connection() as conn:
                if conn is not None:
                    deleted = await delete_old_events(conn)
                    if deleted:
                        logger.info(f"Borrados {deleted} accesos antiguos")
        except Exception as e:
            logger.error(f"Error al borrar accesos antiguos: {e}")

    async def _save(self, access, ip, user_agent):
        ip = valid_ip(ip)
        geo = self.geo_lookup(ip) if ip else {}
        async with self.database.get_connection() as conn:
            if conn is None:
                return
            await insert_event(conn, {
                "podcast_name": self.podcast_name,
                "section": access.section,
                "detail": access.detail,
                "once_a_day": access.once_a_day,
                "ip": ip,
                "user_agent": clean(user_agent or "", MAX_USER_AGENT),
                "country": geo.get("country"),
                "city": geo.get("city"),
                "is_bot": is_bot(user_agent),
            })


class AccessLogMiddleware:
    """Registra las peticiones correctas a partes conocidas de la aplicación.

    Es ASGI puro para no interferir en las respuestas enviadas por partes. Debe
    quedar por dentro de SessionMiddleware, para poder excluir al administrador.
    """

    def __init__(self, app, recorder: AccessRecorder, get_ip):
        self.app = app
        self.recorder = recorder
        self.get_ip = get_ip

    async def __call__(self, scope, receive, send):
        access = None
        if scope["type"] == "http":
            access = classify_request(scope["method"], scope["path"])
        if access is None:
            await self.app(scope, receive, send)
            return

        async def send_and_record(message):
            if message["type"] == "http.response.start" and message["status"] < 400:
                self._record(access, scope)
            await send(message)

        await self.app(scope, receive, send_and_record)

    def _record(self, access, scope):
        from starlette.requests import Request

        try:
            request = Request(scope)
            if scope.get("session", {}).get("is_admin"):
                return
            self.recorder.record(access, self.get_ip(request), request.headers.get("user-agent"))
        except Exception as e:
            logger.error(f"Error al registrar un acceso: {e}")
