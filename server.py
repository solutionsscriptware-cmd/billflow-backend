from fastapi import FastAPI, APIRouter, HTTPException, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from typing import List, Optional
import uuid
from datetime import datetime, timezone, timedelta
import bcrypt
import jwt
from contextlib import asynccontextmanager

from pathlib import Path
from dotenv import load_dotenv
import os
from motor.motor_asyncio import AsyncIOMotorClient
from fastapi import FastAPI
from fastapi.security import HTTPBearer
from fastapi.routing import APIRouter

# Load .env ONLY if it exists (local dev)
ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

# MongoDB connection
MONGO_URL = os.getenv("MONGO_URL")
DB_NAME = os.getenv("DB_NAME")

if not MONGO_URL:
    raise RuntimeError("MONGO_URL is not set")

if not DB_NAME:
    raise RuntimeError("DB_NAME is not set")

client = AsyncIOMotorClient(MONGO_URL)
db = client[DB_NAME]

# JWT Configuration
SECRET_KEY = os.getenv("JWT_SECRET", "CHANGE_THIS_IN_PRODUCTION")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days

app = FastAPI()
api_router = APIRouter(prefix="/api")
security = HTTPBearer()


# ============= MODELS =============
class UserRegister(BaseModel):
    email: EmailStr
    password: str
    name: str
    company_name: Optional[str] = None

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class UserResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    email: str
    name: str
    company_name: Optional[str] = None

class TokenResponse(BaseModel):
    access_token: str
    token_type: str
    user: UserResponse

class Customer(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    name: str
    email: Optional[str] = None
    phone: str
    address: Optional[str] = None
    gst_number: Optional[str] = None
    credit_balance: float = 0.0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class CustomerCreate(BaseModel):
    name: str
    email: Optional[str] = None
    phone: str
    address: Optional[str] = None
    gst_number: Optional[str] = None

class Product(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    name: str
    description: Optional[str] = None
    price: float
    stock: int = 0
    unit: str = "pcs"
    hsn_code: Optional[str] = None
    gst_rate: float = 18.0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ProductCreate(BaseModel):
    name: str
    description: Optional[str] = None
    price: float
    stock: int = 0
    unit: str = "pcs"
    hsn_code: Optional[str] = None
    gst_rate: float = 18.0

class InvoiceItem(BaseModel):
    product_id: str
    product_name: str
    quantity: float
    price: float
    gst_rate: float
    total: float

class Invoice(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    invoice_number: str
    customer_id: str
    customer_name: str
    items: List[InvoiceItem]
    subtotal: float
    gst_amount: float
    total_amount: float
    payment_status: str = "pending"  # pending, paid, partial
    payment_method: Optional[str] = None
    notes: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    paid_amount: float = 0.0
    balance_amount: float = 0.0

class InvoiceCreate(BaseModel):
    customer_id: str
    invoice_date: Optional[str] = None
    items: List[InvoiceItem]
    payment_method: Optional[str] = None
    notes: Optional[str] = None

class Payment(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    invoice_id: str
    invoice_number: str
    customer_id: str
    customer_name: str
    amount: float
    payment_method: str
    payment_date: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    notes: Optional[str] = None

class PaymentCreate(BaseModel):
    invoice_id: str
    amount: float
    payment_method: str
    notes: Optional[str] = None

class CompanySettings(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    company_name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    gst_number: Optional[str] = None
    logo_url: Optional[str] = None

class CompanySettingsUpdate(BaseModel):
    company_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    gst_number: Optional[str] = None
    logo_url: Optional[str] = None

class InvoiceItemUpdate(BaseModel):
    product_id: str
    product_name: str
    quantity: float
    price: float
    gst_rate: float
    total: float


class InvoiceUpdate(BaseModel):
    invoice_date: Optional[str] = None
    items: List[InvoiceItemUpdate]
    notes: Optional[str] = None


# ============= AUTH HELPERS =============
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))

 # ============= Next Invoice No. =============
async def get_next_invoice_number(user_id: str) -> str:
        counter = await db.counters.find_one_and_update(
        {"user_id": user_id, "type": "invoice"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True
    )

        return f"INV-{counter['seq']:05d}"

def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        user = await db.users.find_one({"id": user_id}, {"_id": 0})
        if user is None:
            raise HTTPException(status_code=401, detail="User not found")
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")
    
   
# ============= BASIC ROUTES =============
@api_router.get("/")
async def root():
    return {"message": "BillFlow API - Billing Software Backend"}

# ============= AUTH ROUTES =============
@api_router.post("/auth/register", response_model=TokenResponse)
async def register(user_data: UserRegister):
    existing = await db.users.find_one({"email": user_data.email}, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    
    user_id = str(uuid.uuid4())
    user = {
    "id": user_id,
    "email": user_data.email,
    "password": hash_password(user_data.password),
    "name": user_data.name,
    "company_name": user_data.company_name,
    "created_at": datetime.now(timezone.utc).isoformat()
}

    await db.users.insert_one(user)
    
    # Create default company settings
    company_settings = {
        "user_id": user_id,
        "company_name": user_data.company_name or user_data.name,
        "email": user_data.email,
        "phone": None,
        "address": None,
        "gst_number": None,
        "logo_url": None
    }
    await db.company_settings.insert_one(company_settings)
    
    token = create_access_token({"sub": user_id})
    user_response = UserResponse(id=user_id, email=user["email"], name=user["name"], company_name=user.get("company_name"))
    return TokenResponse(access_token=token, token_type="bearer", user=user_response)

@api_router.post("/auth/login", response_model=TokenResponse)
async def login(credentials: UserLogin):
    user = await db.users.find_one({"email": credentials.email}, {"_id": 0})
    if not user or not verify_password(credentials.password, user["password"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    
    token = create_access_token({"sub": user["id"]})
    user_response = UserResponse(id=user["id"], email=user["email"], name=user["name"], company_name=user.get("company_name"))
    return TokenResponse(access_token=token, token_type="bearer", user=user_response)

@api_router.get("/auth/me", response_model=UserResponse)
async def get_me(current_user: dict = Depends(get_current_user)):
    return UserResponse(**current_user)

# ============= CUSTOMER ROUTES =============
@api_router.post("/customers", response_model=Customer)
async def create_customer(customer_data: CustomerCreate, current_user: dict = Depends(get_current_user)):
    customer = Customer(user_id=current_user["id"], **customer_data.model_dump())
    await db.customers.insert_one(customer.model_dump())
    return customer

@api_router.get("/customers", response_model=List[Customer])
async def get_customers(current_user: dict = Depends(get_current_user)):
    customers = await db.customers.find({"user_id": current_user["id"]}, {"_id": 0}).to_list(1000)
    return customers

@api_router.get("/customers/{customer_id}", response_model=Customer)
async def get_customer(customer_id: str, current_user: dict = Depends(get_current_user)):
    customer = await db.customers.find_one({"id": customer_id, "user_id": current_user["id"]}, {"_id": 0})
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")
    return customer

@api_router.put("/customers/{customer_id}", response_model=Customer)
async def update_customer(customer_id: str, customer_data: CustomerCreate, current_user: dict = Depends(get_current_user)):
    result = await db.customers.update_one(
        {"id": customer_id, "user_id": current_user["id"]},
        {"$set": customer_data.model_dump()}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Customer not found")
    customer = await db.customers.find_one({"id": customer_id}, {"_id": 0})
    return customer

@api_router.delete("/customers/{customer_id}")
async def delete_customer(customer_id: str, current_user: dict = Depends(get_current_user)):
    result = await db.customers.delete_one({"id": customer_id, "user_id": current_user["id"]})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Customer not found")
    return {"message": "Customer deleted successfully"}

# ============= PRODUCT ROUTES =============
@api_router.post("/products", response_model=Product)
async def create_product(product_data: ProductCreate, current_user: dict = Depends(get_current_user)):
    product = Product(user_id=current_user["id"], **product_data.model_dump())
    await db.products.insert_one(product.model_dump())
    return product

@api_router.get("/products", response_model=List[Product])
async def get_products(current_user: dict = Depends(get_current_user)):
    products = await db.products.find({"user_id": current_user["id"]}, {"_id": 0}).to_list(1000)
    return products

@api_router.get("/products/{product_id}", response_model=Product)
async def get_product(product_id: str, current_user: dict = Depends(get_current_user)):
    product = await db.products.find_one({"id": product_id, "user_id": current_user["id"]}, {"_id": 0})
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return product

@api_router.put("/products/{product_id}", response_model=Product)
async def update_product(product_id: str, product_data: ProductCreate, current_user: dict = Depends(get_current_user)):
    result = await db.products.update_one(
        {"id": product_id, "user_id": current_user["id"]},
        {"$set": product_data.model_dump()}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    product = await db.products.find_one({"id": product_id}, {"_id": 0})
    return product

@api_router.delete("/products/{product_id}")
async def delete_product(product_id: str, current_user: dict = Depends(get_current_user)):
    result = await db.products.delete_one({"id": product_id, "user_id": current_user["id"]})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    return {"message": "Product deleted successfully"}

# ============= INVOICE ROUTES =============
@api_router.post("/invoices", response_model=Invoice)
async def create_invoice(invoice_data: InvoiceCreate, current_user: dict = Depends(get_current_user)):
    customer = await db.customers.find_one(
        {"id": invoice_data.customer_id, "user_id": current_user["id"]},
        {"_id": 0}
    )
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")

    # ✅ ATOMIC INVOICE NUMBER
    invoice_number = await get_next_invoice_number(current_user["id"])

    subtotal = sum(item.total for item in invoice_data.items)
    gst_amount = sum((item.total * item.gst_rate / 100) for item in invoice_data.items)
    total_amount = subtotal + gst_amount

    if invoice_data.payment_method:
        paid_amount = total_amount
        balance_amount = 0.0
        payment_status = "paid"
    else:
        paid_amount = 0.0
        balance_amount = total_amount
        payment_status = "pending"

    invoice = Invoice(
        user_id=current_user["id"],
        invoice_number=invoice_number,
        customer_id=invoice_data.customer_id,
        customer_name=customer["name"],
        items=invoice_data.items,
        subtotal=subtotal,
        gst_amount=gst_amount,
        total_amount=total_amount,
        payment_method=invoice_data.payment_method,
        notes=invoice_data.notes,
        payment_status=payment_status,
        paid_amount=paid_amount,
        balance_amount=balance_amount,
        created_at=(
            datetime.fromisoformat(invoice_data.invoice_date).isoformat()
            if invoice_data.invoice_date
            else datetime.now(timezone.utc).isoformat()
        )
    )

    await db.invoices.insert_one(invoice.model_dump())

    # 🔻 Update stock
    for item in invoice_data.items:
        await db.products.update_one(
            {"id": item.product_id, "user_id": current_user["id"]},
            {"$inc": {"stock": -item.quantity}}
        )

    # 💰 Auto payment
    if invoice_data.payment_method:
        payment = Payment(
            user_id=current_user["id"],
            invoice_id=invoice.id,
            invoice_number=invoice.invoice_number,
            customer_id=invoice.customer_id,
            customer_name=invoice.customer_name,
            amount=total_amount,
            payment_method=invoice_data.payment_method
        )
        await db.payments.insert_one(payment.model_dump())

    return invoice



@api_router.get("/invoices", response_model=List[Invoice])
async def get_invoices(current_user: dict = Depends(get_current_user)):
    invoices = await db.invoices.find({"user_id": current_user["id"]}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return invoices

@api_router.get("/invoices/{invoice_id}", response_model=Invoice)
async def get_invoice(invoice_id: str, current_user: dict = Depends(get_current_user)):
    invoice = await db.invoices.find_one({"id": invoice_id, "user_id": current_user["id"]}, {"_id": 0})
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice

@api_router.delete("/invoices/{invoice_id}")
async def delete_invoice(invoice_id: str, current_user: dict = Depends(get_current_user)):
    invoice = await db.invoices.find_one(
        {"id": invoice_id, "user_id": current_user["id"]},
        {"_id": 0}
    )

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # ================= RESTORE PRODUCT STOCK =================
    for item in invoice["items"]:
        await db.products.update_one(
            {"id": item["product_id"], "user_id": current_user["id"]},
            {"$inc": {"stock": item["quantity"]}}
        )

    # ================= DELETE PAYMENTS =================
    await db.payments.delete_many(
        {"invoice_id": invoice_id, "user_id": current_user["id"]}
    )

    # ================= DELETE INVOICE =================
    await db.invoices.delete_one(
        {"id": invoice_id, "user_id": current_user["id"]}
    )

    return {"message": "Invoice and related payments deleted successfully"}


@api_router.put("/invoices/{invoice_id}", response_model=Invoice)
async def update_invoice(
    invoice_id: str,
    invoice_data: InvoiceUpdate,
    current_user: dict = Depends(get_current_user)
):
    invoice = await db.invoices.find_one(
        {"id": invoice_id, "user_id": current_user["id"]},
        {"_id": 0}
    )
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # ================= RESTORE OLD STOCK =================
    for old_item in invoice["items"]:
        await db.products.update_one(
            {"id": old_item["product_id"], "user_id": current_user["id"]},
            {"$inc": {"stock": old_item["quantity"]}}
        )

    # ================= RECALCULATE TOTALS =================
    subtotal = sum(i.total for i in invoice_data.items)
    gst_amount = sum((i.total * i.gst_rate) / 100 for i in invoice_data.items)
    total_amount = subtotal + gst_amount

    paid_amount = invoice.get("paid_amount", 0.0)
    balance_amount = total_amount - paid_amount

    if balance_amount <= 0:
        payment_status = "paid"
        balance_amount = 0.0
    elif paid_amount > 0:
        payment_status = "partial"
    else:
        payment_status = "pending"

    update_data = {
        "items": [i.model_dump() for i in invoice_data.items],
        "subtotal": subtotal,
        "gst_amount": gst_amount,
        "total_amount": total_amount,
        "paid_amount": paid_amount,
        "balance_amount": balance_amount,
        "payment_status": payment_status,
        "notes": invoice_data.notes,
    }

    if invoice_data.invoice_date:
        update_data["created_at"] = (
            datetime.strptime(invoice_data.invoice_date, "%Y-%m-%d")
            .replace(tzinfo=timezone.utc)
            .isoformat()
        )

    await db.invoices.update_one(
        {"id": invoice_id},
        {"$set": update_data}
    )

    # ================= DEDUCT NEW STOCK =================
    for new_item in invoice_data.items:
        await db.products.update_one(
            {"id": new_item.product_id, "user_id": current_user["id"]},
            {"$inc": {"stock": -new_item.quantity}}
        )

    updated_invoice = await db.invoices.find_one(
        {"id": invoice_id},
        {"_id": 0}
    )

    return updated_invoice


# ============= PAYMENT ROUTES =============
@api_router.post("/payments", response_model=Payment)
async def create_payment(payment_data: PaymentCreate, current_user: dict = Depends(get_current_user)):
    invoice = await db.invoices.find_one(
        {"id": payment_data.invoice_id, "user_id": current_user["id"]},
        {"_id": 0}
    )
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    payment = Payment(
        user_id=current_user["id"],
        invoice_id=payment_data.invoice_id,
        invoice_number=invoice["invoice_number"],
        customer_id=invoice["customer_id"],
        customer_name=invoice["customer_name"],
        amount=payment_data.amount,
        payment_method=payment_data.payment_method,
        notes=payment_data.notes
    )

    await db.payments.insert_one(payment.model_dump())

    # ✅ FIX-2: recalculate totals
    payments = await db.payments.find(
        {"invoice_id": payment_data.invoice_id}, {"_id": 0}
    ).to_list(1000)

    total_paid = sum(p["amount"] for p in payments)
    balance_amount = invoice["total_amount"] - total_paid

    if balance_amount <= 0:
        payment_status = "paid"
        balance_amount = 0.0
    elif total_paid > 0:
        payment_status = "partial"
    else:
        payment_status = "pending"

    # ✅ update invoice correctly
    await db.invoices.update_one(
        {"id": payment_data.invoice_id},
        {
            "$set": {
                "payment_status": payment_status,
                "paid_amount": total_paid,
                "balance_amount": balance_amount,
                "payment_method": payment_data.payment_method
            }
        }
    )

    return payment


@api_router.get("/payments", response_model=List[Payment])
async def get_payments(current_user: dict = Depends(get_current_user)):
    payments = await db.payments.find({"user_id": current_user["id"]}, {"_id": 0}).sort("payment_date", -1).to_list(1000)
    return payments

# ============= SETTINGS ROUTES =============
@api_router.get("/settings/company", response_model=CompanySettings)
async def get_company_settings(current_user: dict = Depends(get_current_user)):
    settings = await db.company_settings.find_one({"user_id": current_user["id"]}, {"_id": 0})
    if not settings:
        # Create default settings
        settings = {
            "user_id": current_user["id"],
            "company_name": current_user.get("company_name", current_user["name"]),
            "email": current_user["email"],
            "phone": None,
            "address": None,
            "gst_number": None,
            "logo_url": None
        }
        await db.company_settings.insert_one(settings)
    return CompanySettings(**settings)

@api_router.put("/settings/company", response_model=CompanySettings)
async def update_company_settings(settings_data: CompanySettingsUpdate, current_user: dict = Depends(get_current_user)):
    update_data = {k: v for k, v in settings_data.model_dump().items() if v is not None}
    if not update_data:
        raise HTTPException(status_code=400, detail="No data to update")
    
    await db.company_settings.update_one(
        {"user_id": current_user["id"]},
        {"$set": update_data},
        upsert=True
    )
    
    settings = await db.company_settings.find_one({"user_id": current_user["id"]}, {"_id": 0})
    return CompanySettings(**settings)

# ============= DASHBOARD STATS =============
@api_router.get("/dashboard/stats")
async def get_dashboard_stats(current_user: dict = Depends(get_current_user)):
    # Get counts
    total_customers = await db.customers.count_documents({"user_id": current_user["id"]})
    total_products = await db.products.count_documents({"user_id": current_user["id"]})
    total_invoices = await db.invoices.count_documents({"user_id": current_user["id"]})
    
    # Calculate revenue
    invoices = await db.invoices.find({"user_id": current_user["id"]}, {"_id": 0}).to_list(1000)
    total_revenue = sum(inv["total_amount"] for inv in invoices)
    paid_revenue = sum(inv.get("paid_amount", 0) for inv in invoices)
    pending_revenue = sum(inv.get("balance_amount", 0) for inv in invoices)

    
    # Recent invoices
    recent_invoices = await db.invoices.find({"user_id": current_user["id"]}, {"_id": 0}).sort("created_at", -1).limit(5).to_list(5)
    
    # Monthly revenue (last 6 months)
    from datetime import datetime
    monthly_data = []
    for i in range(6):
        month = datetime.now(timezone.utc).replace(day=1) - timedelta(days=30 * i)
        month_start = month.replace(day=1).isoformat()
        if i == 0:
            month_end = datetime.now(timezone.utc).isoformat()
        else:
            next_month = month.replace(day=28) + timedelta(days=4)
            month_end = (next_month - timedelta(days=next_month.day)).isoformat()
        
        month_invoices = await db.invoices.find({
            "user_id": current_user["id"],
            "created_at": {"$gte": month_start, "$lt": month_end}
        }, {"_id": 0}).to_list(1000)
        
        revenue = sum(inv["total_amount"] for inv in month_invoices)
        monthly_data.append({
            "month": month.strftime("%b %Y"),
            "revenue": revenue
        })
    
    monthly_data.reverse()
    
    return {
        "total_customers": total_customers,
        "total_products": total_products,
        "total_invoices": total_invoices,
        "total_revenue": total_revenue,
        "paid_revenue": paid_revenue,
        "pending_revenue": pending_revenue,
        "recent_invoices": recent_invoices,
        "monthly_revenue": monthly_data
    }

# Include router
app.include_router(api_router)

from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://192.168.10.54:5173",
        "https://invzap-pwa.vercel.app",
        "https://billflow-frontend.vercel.app",
    ],
    allow_credentials=False,   # ✅ MUST be False for JWT header auth
    allow_methods=["*"],
    allow_headers=["*"],       # ✅ allows Authorization header
)


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
    #===========OK=============
    if __name__ == "__main__":
        import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("server:app", host="0.0.0.0", port=port, log_level="info")
