from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field
import uuid

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.models.plaid_account import PlaidAccount
from app.core.audit import write_audit_entry
from app.core.config import settings
from app.models.plaid_item import PlaidItem


def _plaid_client():
    if not settings.PLAID_CLIENT_ID or not settings.PLAID_SECRET:
        raise HTTPException(status_code=503, detail="Plaid Sandbox credentials are not configured")
    import plaid
    from plaid.api import plaid_api
    configuration = plaid.Configuration(
        host=plaid.Environment.Sandbox,
        api_key={"clientId": settings.PLAID_CLIENT_ID, "secret": settings.PLAID_SECRET},
    )
    return plaid_api.PlaidApi(plaid.ApiClient(configuration))

router = APIRouter(prefix="/api/v1", tags=["accounts"])


class ManualAccountRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mask: str = Field(min_length=4, max_length=4, pattern=r"^\d{4}$")
    type: str = Field(default="depository", max_length=50)
    balance_current: int | float | str | None = None
    balance_available: int | float | str | None = None


@router.get("/accounts")
async def get_accounts(
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Get all linked Plaid accounts for the user.
    """
    accounts = db.query(PlaidAccount).filter(
        PlaidAccount.user_id == user_id
    ).all()

    return {
        "accounts": [
            {
                "id": acc.id,
                "name": acc.name,
                "mask": acc.mask,
                "type": acc.type,
                "balance_current": acc.balance_current,
                "balance_available": acc.balance_available,
            }
            for acc in accounts
        ]
    }


@router.post("/accounts")
async def add_account(request: ManualAccountRequest, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    account = PlaidAccount(
        id=f"manual_{uuid.uuid4().hex[:20]}",
        user_id=user_id,
        name=request.name.strip(),
        mask=request.mask,
        type=request.type,
        balance_current=str(request.balance_current if request.balance_current is not None else "0.00"),
        balance_available=str(request.balance_available if request.balance_available is not None else "0.00"),
    )
    db.add(account)
    write_audit_entry(db, user_id, "ACCOUNT_ADD", {"account_id": account.id, "name": account.name, "mask": account.mask, "source": "manual"})
    db.commit()
    item = {"id": account.id, "name": account.name, "mask": account.mask, "type": account.type, "balance_current": account.balance_current, "balance_available": account.balance_available}
    return {**item, "account": item}


@router.delete("/accounts/{account_id}")
async def delete_account(account_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    account = db.query(PlaidAccount).filter(PlaidAccount.id == account_id, PlaidAccount.user_id == user_id).first()
    if not account:
        raise HTTPException(status_code=404, detail="Funding account not found")
    if account.payment_intents:
        raise HTTPException(status_code=409, detail="This account is referenced by payment history and cannot be removed")
    write_audit_entry(db, user_id, "ACCOUNT_REMOVE", {"account_id": account.id, "name": account.name})
    db.delete(account)
    db.commit()
    return {"status": "removed", "account_id": account_id}


@router.post("/accounts/plaid/link-token")
async def plaid_link_token(user_id: str = Depends(get_current_user_id)):
    client = _plaid_client()
    from plaid.model.country_code import CountryCode
    from plaid.model.link_token_create_request import LinkTokenCreateRequest
    from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
    from plaid.model.products import Products
    request = LinkTokenCreateRequest(
        user=LinkTokenCreateRequestUser(client_user_id=user_id),
        client_name="Life Admin Agent",
        products=[Products("transactions")],
        country_codes=[CountryCode("US")],
        language="en",
    )
    try:
        result = client.link_token_create(request)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Plaid Sandbox could not create a Link token") from exc
    return {"link_token": result.link_token, "expiration": result.expiration}


@router.post("/accounts/plaid/exchange")
async def plaid_exchange(request: dict, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    public_token = request.get("public_token")
    if not isinstance(public_token, str) or not public_token.startswith("public-"):
        raise HTTPException(status_code=400, detail="A valid Plaid public token is required")
    client = _plaid_client()
    from plaid.model.accounts_get_request import AccountsGetRequest
    from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
    from plaid.model.item_get_request import ItemGetRequest
    from plaid.model.country_code import CountryCode
    try:
        exchanged = client.item_public_token_exchange(ItemPublicTokenExchangeRequest(public_token=public_token))
        item_id = exchanged.item_id
        access_token = exchanged.access_token
        item_data = client.item_get(ItemGetRequest(access_token=access_token))
        institution_name = request.get("institution_name")
        institution_id = getattr(item_data.item, "institution_id", None)
        if institution_id:
            try:
                from plaid.model.institutions_get_by_id_request import InstitutionsGetByIdRequest
                institution = client.institutions_get_by_id(InstitutionsGetByIdRequest(institution_id=institution_id, country_codes=[CountryCode("US")]))
                institution_name = institution.institution.name
            except Exception:
                pass
        account_response = client.accounts_get(AccountsGetRequest(access_token=access_token))
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Plaid Sandbox token exchange failed") from exc
    item = db.query(PlaidItem).filter(PlaidItem.item_id == item_id, PlaidItem.user_id == user_id).first()
    if not item:
        item = PlaidItem(item_id=item_id, user_id=user_id, access_token=access_token)
        db.add(item)
    item.access_token = access_token
    item.institution_name = institution_name
    added = []
    for plaid_account in account_response.accounts:
        existing = db.query(PlaidAccount).filter(PlaidAccount.id == plaid_account.account_id, PlaidAccount.user_id == user_id).first()
        if existing:
            added.append(existing)
            continue
        mask = str(plaid_account.mask or "")[-4:]
        if len(mask) != 4 or not mask.isdigit():
            continue
        balance = plaid_account.balances
        account = PlaidAccount(
            id=plaid_account.account_id,
            user_id=user_id,
            name=f"{institution_name or 'Plaid Sandbox'} {plaid_account.name}",
            mask=mask,
            type=str(plaid_account.type),
            balance_current=str(balance.current or 0),
            balance_available=str(balance.available or 0),
        )
        db.add(account)
        added.append(account)
    write_audit_entry(db, user_id, "PLAID_ITEM_CONNECTED", {"item_id": item_id, "accounts_linked": len(added)})
    db.commit()
    return {"item_id": item_id, "accounts": [{"id": account.id, "name": account.name, "mask": account.mask, "type": account.type, "balance_current": account.balance_current, "balance_available": account.balance_available} for account in added]}


@router.post("/accounts/plaid/sync")
async def plaid_sync(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    """Fetch incremental transactions from each linked Plaid Sandbox item."""
    client = _plaid_client()
    from plaid.model.transactions_sync_request import TransactionsSyncRequest

    items = db.query(PlaidItem).filter(PlaidItem.user_id == user_id).all()
    synced = []
    for item in items:
        cursor = item.transactions_cursor
        transactions = []
        try:
            while True:
                response = client.transactions_sync(TransactionsSyncRequest(
                    access_token=item.access_token,
                    cursor=cursor,
                    count=500,
                ))
                for transaction in response.added:
                    transactions.append({
                        "transaction_id": transaction.transaction_id,
                        "account_id": transaction.account_id,
                        "date": str(transaction.date),
                        "name": transaction.name,
                        "merchant_name": transaction.merchant_name,
                        "amount": transaction.amount,
                        "currency": transaction.iso_currency_code,
                        "category": transaction.personal_finance_category.primary
                            if transaction.personal_finance_category else None,
                    })
                cursor = response.next_cursor
                if not response.has_more:
                    break
            item.transactions_cursor = cursor
            synced.append({"item_id": item.item_id, "added": transactions})
        except Exception as exc:
            db.rollback()
            raise HTTPException(status_code=502, detail="Plaid Sandbox transaction sync failed") from exc
    write_audit_entry(db, user_id, "PLAID_TRANSACTIONS_SYNC", {
        "items_synced": len(synced),
        "transactions_added": sum(len(row["added"]) for row in synced),
    })
    db.commit()
    return {"items": synced, "added_count": sum(len(row["added"]) for row in synced)}
