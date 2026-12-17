"""Bokiy: servidor de PRUEBA (dinero simulado, no mueve plata real)."""
import hashlib
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

import bcrypt
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import ForeignKey, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

# ---------------------------------------------------------------- configuración
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./bokiy.db")
if DATABASE_URL.startswith("postgres://"):  # algunos hostings usan este prefijo
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

DEMO_PHONE = "+59170000000"
DEMO_PIN = os.getenv("DEMO_PIN", "1983")
MAX_ATTEMPTS = 5          # intentos fallidos antes de bloquear
LOCK_MINUTES = 15         # minutos de bloqueo
SESSION_HOURS = 12        # duración de la sesión
MAX_ACCOUNTS = 10
SIMULATED_BALANCE_CENTS = 150000  # Bs 1.500,00 de saldo simulado al vincular una cuenta

engine = create_engine(
    DATABASE_URL,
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


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def verify_pin(db: Session, user: User, pin: str, msg: str) -> None:
    """Revisa el PIN y bloquea la cuenta unos minutos si hay demasiados intentos fallidos."""
    if user.locked_until and user.locked_until > now():
        raise HTTPException(429, "Demasiados intentos fallidos. Intenta de nuevo en unos minutos.")
    if not bcrypt.checkpw(pin.encode(), user.pin_hash.encode()):
        user.failed_attempts += 1
        if user.failed_attempts >= MAX_ATTEMPTS:
            user.locked_until = now() + timedelta(minutes=LOCK_MINUTES)
            user.failed_attempts = 0
        db.commit()
        raise HTTPException(401, msg)
    user.failed_attempts = 0
    user.locked_until = None
    db.commit()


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
    with SessionLocal() as db:
        seed(db)
    yield


app = FastAPI(title="Bokiy API (prueba)", lifespan=lifespan)


# ---------------------------------------------------------------- datos de entrada
class LoginIn(BaseModel):
    phone: str = Field(min_length=8, max_length=20)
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


@app.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.phone == body.phone))
    if not user:
        raise HTTPException(401, "Teléfono o PIN incorrecto")  # mismo mensaje: no revela si el usuario existe
    verify_pin(db, user, body.pin, "Teléfono o PIN incorrecto")
    token = secrets.token_urlsafe(32)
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
    verify_pin(db, user, body.current_pin, "PIN actual incorrecto")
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
    return FileResponse(Path(__file__).parent / "index.html")
