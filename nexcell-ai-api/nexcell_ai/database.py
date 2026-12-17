"""
Gestor de base de datos asíncrono con SQLAlchemy 2.0 + asyncmy.
Compatible con MySQL, PostgreSQL y SQLite.
"""
import logging
import os
import ssl
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Optional

from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DBConfig:
    """Configuración de conexión a base de datos desde variables de entorno."""
    dialect: str = "mysql"           # mysql, postgresql, sqlite
    host: str = "localhost"
    port: int = 3306
    database: str = "nexcell_db"
    user: str = "root"
    password: str = ""
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout: int = 30
    pool_recycle: int = 3600
    ssl: bool = False                # Conexión cifrada (TLS) a MySQL
    ssl_ca: str = ""                 # Certificado CA para verificar al servidor (opcional)

    @classmethod
    def from_env(cls) -> "DBConfig":
        """Crea configuración desde variables de entorno.

        Variables requeridas: DB_PASS (sin default por seguridad)
        Variables opcionales: DB_DIALECT, DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_POOL_SIZE, DB_MAX_OVERFLOW
        """
        dialect = os.getenv("DB_DIALECT", "mysql")

        # Validar password obligatorio
        password = os.getenv("DB_PASS")
        if not password:
            raise ValueError("DB_PASS es obligatorio. Configúralo en .env")

        return cls(
            dialect=dialect,
            host=os.getenv("DB_HOST", "localhost"),
            port=int(os.getenv("DB_PORT", "3306" if dialect == "mysql" else "5432")),
            database=os.getenv("DB_NAME", "nexcell_db"),
            user=os.getenv("DB_USER", "root"),
            password=password,
            pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
            max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "10")),
            pool_timeout=int(os.getenv("DB_POOL_TIMEOUT", "30")),
            pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "3600")),
            ssl=os.getenv("DB_SSL", "false").strip().lower() in ("1", "true", "yes", "si", "sí"),
            ssl_ca=os.getenv("DB_SSL_CA", "").strip(),
        )

    def connect_args(self) -> dict:
        """Argumentos extra del driver. Con DB_SSL=true la conexión va cifrada (TLS).

        - Con DB_SSL_CA: se verifica el certificado del servidor (recomendado en producción).
        - Sin DB_SSL_CA: se cifra pero NO se verifica la identidad (MySQL genera un certificado
          propio; sirve para desarrollo local, donde además evita el error 2061).
        """
        if self.dialect != "mysql" or not self.ssl:
            return {}
        if self.ssl_ca:
            contexto = ssl.create_default_context(cafile=self.ssl_ca)
        else:
            contexto = ssl.create_default_context()
            contexto.check_hostname = False
            contexto.verify_mode = ssl.CERT_NONE
        return {"ssl": contexto}

    def build_url(self) -> URL:
        """Construye URL de conexión SQLAlchemy según dialecto."""
        if self.dialect == "sqlite":
            return URL.create(
                drivername="sqlite+aiosqlite",
                database=self.database,
            )

        driver = "asyncmy" if self.dialect == "mysql" else "asyncpg"
        return URL.create(
            drivername=f"{self.dialect}+{driver}",
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.database,
            query={"charset": "utf8mb4"} if self.dialect == "mysql" else {},
        )


class DatabaseManager:
    """Gestor de pool de conexiones asíncrono con health checks."""

    def __init__(self, config: DBConfig):
        self.config = config
        self._engine: Optional[AsyncEngine] = None
        self._session_factory: Optional[async_sessionmaker[AsyncSession]] = None

    async def connect(self) -> None:
        """Inicializa engine y pool de conexiones."""
        if self._engine is not None:
            return

        url = self.config.build_url()

        # Configuración común del pool
        pool_kwargs = {
            "poolclass": AsyncAdaptedQueuePool,
            "pool_size": self.config.pool_size,
            "max_overflow": self.config.max_overflow,
            "pool_timeout": self.config.pool_timeout,
            "pool_recycle": self.config.pool_recycle,
            "pool_pre_ping": True,  # Verifica conexión antes de usar
        }

        # SQLite no usa pool tradicional
        if self.config.dialect == "sqlite":
            pool_kwargs = {"poolclass": None}

        argumentos = self.config.connect_args()
        if argumentos:
            pool_kwargs["connect_args"] = argumentos

        self._engine = create_async_engine(url, **pool_kwargs)
        self._session_factory = async_sessionmaker(
            self._engine, expire_on_commit=False, class_=AsyncSession
        )

    async def disconnect(self) -> None:
        """Cierra el pool de conexiones."""
        if self._engine:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession, None]:
        """Context manager para sesión transaccional."""
        if not self._session_factory:
            await self.connect()
        async with self._session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def execute(self, query: str, params: dict | None = None) -> list[dict[str, Any]]:
        """Ejecuta SELECT y retorna lista de diccionarios."""
        async with self.session() as session:
            result = await session.execute(text(query), params or {})
            return [dict(row._mapping) for row in result.fetchall()]

    async def execute_scalar(self, query: str, params: dict | None = None) -> Any:
        """Ejecuta query y retorna un valor escalar."""
        async with self.session() as session:
            result = await session.execute(text(query), params or {})
            return result.scalar()

    async def execute_one(self, query: str, params: dict | None = None) -> dict[str, Any] | None:
        """Ejecuta SELECT y retorna una fila o None."""
        async with self.session() as session:
            result = await session.execute(text(query), params or {})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def execute_update(self, query: str, params: dict | None = None) -> int:
        """Ejecuta INSERT/UPDATE/DELETE y retorna filas afectadas."""
        async with self.session() as session:
            result = await session.execute(text(query), params or {})
            return result.rowcount

    async def health_check(self) -> bool:
        """Verifica conectividad a la BD."""
        try:
            async with self.session() as session:
                await session.execute(text("SELECT 1"))
            return True
        except (SQLAlchemyError, OSError) as e:
            logger.error("Health check BD falló: %s: %s", type(e).__name__, str(e)[:300])
            return False

    async def get_table_info(self, table_name: str) -> list[dict[str, Any]]:
        """Obtiene información de columnas de una tabla."""
        if self.config.dialect == "mysql":
            query = """
                SELECT COLUMN_NAME as name, DATA_TYPE as type, IS_NULLABLE as nullable,
                       COLUMN_DEFAULT as default_val, COLUMN_KEY as key_type
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = :db AND TABLE_NAME = :table
                ORDER BY ORDINAL_POSITION
            """
        elif self.config.dialect == "postgresql":
            query = """
                SELECT column_name as name, data_type as type, is_nullable as nullable,
                       column_default as default_val,
                       CASE WHEN column_name = ANY(
                           SELECT a.attname FROM pg_index i
                           JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
                           WHERE i.indrelid = :table::regclass AND i.indisprimary
                       ) THEN 'PRI' ELSE '' END as key_type
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = :table
                ORDER BY ordinal_position
            """
        else:
            query = f"PRAGMA table_info({table_name})"

        async with self.session() as session:
            result = await session.execute(text(query), {"db": self.config.database, "table": table_name})
            return [dict(row._mapping) for row in result.fetchall()]


# Instancia global para compatibilidad (se inicializa en main.py lifespan)
db_manager: Optional[DatabaseManager] = None


async def get_db_manager() -> DatabaseManager:
    """Dependency para FastAPI - retorna el manager global."""
    global db_manager
    if db_manager is None:
        config = DBConfig.from_env()
        db_manager = DatabaseManager(config)
        await db_manager.connect()
    return db_manager