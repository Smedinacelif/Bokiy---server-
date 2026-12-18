"""Bokiy: servidor de PRUEBA (dinero simulado, no mueve plata real)."""
import hashlib
import os
import re
import secrets
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

import bcrypt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import ForeignKey, String, create_engine, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

# ---------------------------------------------------------------- configuración
# Variables de entorno que se pueden cambiar en Render (Environment):
#   DATABASE_URL  dirección de la base de datos (Neon, Supabase...). Sin ella usa un archivo temporal.
#   VERIFY_CODE   código fijo de verificación de prueba (por defecto 123456).
#   SEED_DEMO     1 crea la cuenta de demo (70000000, PIN 1983). Poner 0 para quitarla.
#   RATE_LIMIT    máximo de pedidos de acceso por minuto y por IP (0 lo desactiva).
#   DISABLE_DOCS  1 apaga la página /docs.


def normalize_db_url(url: str) -> str:
    """Neon y otros dan 'postgres://' o 'postgresql://'; SQLAlchemy necesita indicar el driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = normalize_db_url(os.getenv("DATABASE_URL", "sqlite:///./bokiy.db"))
VERIFY_CODE = os.getenv("VERIFY_CODE", "123456")
SEED_DEMO = os.getenv("SEED_DEMO", "1").lower() in ("1", "true", "yes")
RATE_LIMIT = int(os.getenv("RATE_LIMIT", "40"))
DISABLE_DOCS = os.getenv("DISABLE_DOCS", "0").lower() in ("1", "true", "yes")

DEMO_PHONE = "70000000"
DEMO_PIN = os.getenv("DEMO_PIN", "1983")
MAX_ATTEMPTS = 5          # intentos fallidos antes de bloquear
LOCK_MINUTES = 15         # minutos de bloqueo
SESSION_HOURS = 12        # duración de la sesión
MAX_ACCOUNTS = 10
SIMULATED_BALANCE_CENTS = 150000  # Bs 1.500,00 de saldo simulado al vincular una cuenta

PHONE_RE = r"^[67]\d{7}$"
EMAIL_RE = r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$"

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,  # revisa la conexión antes de usarla (las bases gratis se duermen)
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------- tablas
class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(120))
    pin_hash: Mapped[str] = mapped_column(String(100))
    failed_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[Optional[datetime]] = mapped_column(default=None)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime]


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    bank: Mapped[str] = mapped_column(String(60))
    tag: Mapped[str] = mapped_column(String(4))
    kind: Mapped[str] = mapped_column(String(10))
    last4: Mapped[str] = mapped_column(String(4))
    balance_cents: Mapped[int]  # el dinero se guarda en centavos para evitar errores de decimales


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    merchant: Mapped[str] = mapped_column(String(80))
    amount_cents: Mapped[int]
    ref: Mapped[str] = mapped_column(String(12))
    created_at: Mapped[datetime]


# ---------------------------------------------------------------- utilidades
def hash_pin(pin: str) -> str:
    return bcrypt.hashpw(pin.encode(), bcrypt.gensalt()).decode()


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def weak_pin(pin: str) -> bool:
    return bool(re.fullmatch(r"(\d)\1{3}", pin)) or pin in "0123456789" or pin in "9876543210"


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


_hits: dict = defaultdict(deque)


def rate_limit(request: Request) -> None:
    """Limita los pedidos de acceso por IP para frenar intentos masivos."""
    if RATE_LIMIT <= 0:
        return
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    ip = forwarded or (request.client.host if request.client else "?")
    t = time.monotonic()
    q = _hits[ip]
    while q and t - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise HTTPException(429, "Demasiados intentos. Espera un minuto e intenta de nuevo.")
    q.append(t)
    if len(_hits) > 5000:  # no dejar crecer la memoria
        for k in [k for k, v in _hits.items() if not v]:
            del _hits[k]


def verify_pin(db: Session, user: User, pin: str, msg: str, status: int = 401) -> None:
    """Revisa el PIN y bloquea la cuenta unos minutos si hay demasiados intentos fallidos."""
    if user.locked_until and user.locked_until > now():
        raise HTTPException(429, "Demasiados intentos fallidos. Intenta de nuevo en unos minutos.")
    if not bcrypt.checkpw(pin.encode(), user.pin_hash.encode()):
        user.failed_attempts += 1
        if user.failed_attempts >= MAX_ATTEMPTS:
            user.locked_until = now() + timedelta(minutes=LOCK_MINUTES)
            user.failed_attempts = 0
        db.commit()
        raise HTTPException(status, msg)
    user.failed_attempts = 0
    user.locked_until = None
    db.commit()


def check_code(code: str) -> None:
    if not secrets.compare_digest(code, VERIFY_CODE):
        raise HTTPException(400, "Código incorrecto")


def current_user(authorization: Optional[str] = Header(default=None), db: Session = Depends(get_db)) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "No autenticado")
    s = db.get(LoginSession, sha(authorization[7:]))
    if not s or s.expires_at < now():
        raise HTTPException(401, "Sesión vencida")
    return db.get(User, s.user_id)


def account_out(a: Account) -> dict:
    return {"id": a.id, "bank": a.bank, "tag": a.tag, "kind": a.kind, "last4": a.last4, "balance_cents": a.balance_cents}


def payment_out(p: Payment, a: Account) -> dict:
    return {
        "id": p.id, "ref": p.ref, "merchant": p.merchant, "amount_cents": p.amount_cents,
        "account": {"bank": a.bank, "last4": a.last4}, "created_at": p.created_at.isoformat() + "Z",
    }


# ---------------------------------------------------------------- datos de ejemplo
def seed(db: Session) -> None:
    if db.scalar(select(User).where(User.phone == DEMO_PHONE)):
        return
    u = User(
        phone=DEMO_PHONE, name="Santiago Medinaceli", address="Calle Ejemplo 123, Sopocachi, La Paz",
        email="santiago@ejemplo.com", pin_hash=hash_pin(DEMO_PIN),
    )
    db.add(u)
    db.flush()
    banks = [
        ("Banco Unión", "BU", "savings", "4821", 524000),
        ("Banco Nacional de Bolivia", "BNB", "savings", "1937", 311550),
        ("Banco Mercantil Santa Cruz", "BM", "checking", "7702", 410000),
        ("BancoSol", "BS", "savings", "0356", 2210),
    ]
    accts = []
    for bank, tag, kind, last4, bal in banks:
        a = Account(user_id=u.id, bank=bank, tag=tag, kind=kind, last4=last4, balance_cents=bal)
        db.add(a)
        accts.append(a)
    db.flush()
    for merchant, cents, days in [("Farmacia Chávez", 6400, 1), ("Teleférico Línea Roja", 300, 3), ("Mercado Rodríguez", 11280, 4)]:
        db.add(Payment(
            user_id=u.id, account_id=accts[0].id, merchant=merchant, amount_cents=cents,
            ref="BK-" + str(100000 + secrets.randbelow(900000)), created_at=now() - timedelta(days=days),
        ))
    db.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    if SEED_DEMO:
        with SessionLocal() as db:
            seed(db)
    yield


app = FastAPI(
    title="Bokiy API (prueba)",
    lifespan=lifespan,
    docs_url=None if DISABLE_DOCS else "/docs",
    redoc_url=None,
    openapi_url=None if DISABLE_DOCS else "/openapi.json",
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    return response


# ---------------------------------------------------------------- datos de entrada
class PhoneIn(BaseModel):
    phone: str = Field(pattern=PHONE_RE)


class VerifyIn(PhoneIn):
    code: str = Field(pattern=r"^\d{6}$")


class RegisterIn(VerifyIn):
    pin: str = Field(pattern=r"^\d{4}$")
    name: str = Field(min_length=5, max_length=80)
    email: str = Field(max_length=120, pattern=EMAIL_RE)
    address: str = Field(min_length=5, max_length=120)

    @field_validator("name", "address")
    @classmethod
    def tidy(cls, v: str) -> str:
        return " ".join(v.split())

    @field_validator("name")
    @classmethod
    def full_name(cls, v: str) -> str:
        if " " not in v:
            raise ValueError("Escribe nombre y apellido")
        return v


class LoginIn(PhoneIn):
    pin: str = Field(pattern=r"^\d{4}$")


class ChangePinIn(BaseModel):
    current_pin: str = Field(pattern=r"^\d{4}$")
    new_pin: str = Field(pattern=r"^\d{4}$")


class AccountIn(BaseModel):
    bank: str = Field(min_length=2, max_length=60)
    tag: str = Field(min_length=1, max_length=4)
    kind: Literal["savings", "checking"] = "savings"
    last4: str = Field(pattern=r"^\d{4}$")


class PaymentIn(BaseModel):
    account_id: int
    merchant: str = Field(min_length=1, max_length=80)
    amount_cents: int = Field(gt=0, le=5_000_000)  # máximo Bs 50.000 por pago de prueba


# ---------------------------------------------------------------- rutas
@app.get("/health")
def health():
    return {"ok": True}


@app.post("/auth/start")
def auth_start(body: PhoneIn, db: Session = Depends(get_db), _: None = Depends(rate_limit)):
    """Paso 1 del registro: avisa si el número ya tiene cuenta. (En producción aquí se envía el SMS.)"""
    if db.scalar(select(User).where(User.phone == body.phone)):
        raise HTTPException(409, "Este número ya tiene una cuenta")
    return {"ok": True}


@app.post("/auth/verify")
def auth_verify(body: VerifyIn, _: None = Depends(rate_limit)):
    """Paso 2 del registro: revisa el código."""
    check_code(body.code)
    return {"ok": True}


@app.post("/auth/register", status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db), _: None = Depends(rate_limit)):
    check_code(body.code)
    if weak_pin(body.pin):
        raise HTTPException(400, "PIN demasiado obvio")
    if db.scalar(select(User).where(User.phone == body.phone)):
        raise HTTPException(409, "Este número ya tiene una cuenta")
    db.add(User(
        phone=body.phone, name=body.name, address=body.address, email=body.email.lower(),
        pin_hash=hash_pin(body.pin),
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Este número ya tiene una cuenta")
    return {"ok": True}


@app.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db), _: None = Depends(rate_limit)):
    user = db.scalar(select(User).where(User.phone == body.phone))
    if not user:
        raise HTTPException(401, "Celular o PIN incorrecto")  # mismo mensaje: no revela si el usuario existe
    verify_pin(db, user, body.pin, "Celular o PIN incorrecto")
    token = secrets.token_urlsafe(32)
    db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    db.add(LoginSession(token_hash=sha(token), user_id=user.id, expires_at=now() + timedelta(hours=SESSION_HOURS)))
    db.commit()
    return {"token": token, "name": user.name}


@app.post("/auth/logout")
def logout(authorization: Optional[str] = Header(default=None), db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = db.get(LoginSession, sha(authorization[7:]))
    if s:
        db.delete(s)
        db.commit()
    return {"ok": True}


@app.get("/me")
def me(user: User = Depends(current_user)):
    return {"name": user.name, "address": user.address, "email": user.email, "phone": user.phone}


@app.post("/me/pin")
def change_pin(body: ChangePinIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if body.new_pin == body.current_pin:
        raise HTTPException(400, "El nuevo PIN debe ser distinto al actual")
    if weak_pin(body.new_pin):
        raise HTTPException(400, "PIN demasiado obvio")
    verify_pin(db, user, body.current_pin, "PIN actual incorrecto", status=403)  # 403: no confundir con sesión vencida (401)
    user.pin_hash = hash_pin(body.new_pin)
    db.commit()
    return {"ok": True}


@app.get("/accounts")
def list_accounts(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(select(Account).where(Account.user_id == user.id).order_by(Account.id)).all()
    return [account_out(a) for a in rows]


@app.post("/accounts")
def add_account(body: AccountIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    count = len(db.scalars(select(Account).where(Account.user_id == user.id)).all())
    if count >= MAX_ACCOUNTS:
        raise HTTPException(400, "Llegaste al máximo de cuentas vinculadas")
    a = Account(user_id=user.id, bank=body.bank, tag=body.tag, kind=body.kind, last4=body.last4, balance_cents=SIMULATED_BALANCE_CENTS)
    db.add(a)
    db.commit()
    return account_out(a)


@app.post("/payments")
def make_payment(body: PaymentIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    a = db.get(Account, body.account_id)
    if not a or a.user_id != user.id:
        raise HTTPException(404, "Cuenta no encontrada")
    if a.balance_cents < body.amount_cents:
        raise HTTPException(400, "Saldo insuficiente")
    a.balance_cents -= body.amount_cents
    p = Payment(
        user_id=user.id, account_id=a.id, merchant=body.merchant, amount_cents=body.amount_cents,
        ref="BK-" + str(100000 + secrets.randbelow(900000)), created_at=now(),
    )
    db.add(p)
    db.commit()
    return payment_out(p, a)


@app.get("/payments")
def list_payments(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(select(Payment).where(Payment.user_id == user.id).order_by(Payment.created_at.desc()).limit(50)).all()
    return [payment_out(p, db.get(Account, p.account_id)) for p in rows]


@app.get("/")
def home_page():
    return FileResponse(Path(__file__).parent / "index.html", headers={"Cache-Control": "no-cache"})
