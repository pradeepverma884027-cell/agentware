from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
import uuid
import base64
import json

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.core.audit import write_audit_entry
from app.models.form_fill_session import FormFillSession
from app.core.config import settings

router = APIRouter(prefix="/api/v1", tags=["forms"])

# Demo form templates for the 3 demo forms
DEMO_FORMS = {
    "insurance_claim": {
        "form_type": "insurance_claim",
        "fields": [
            {"field_name": "patient_name", "page": 0, "x": 100, "y": 150},
            {"field_name": "date_of_birth", "page": 0, "x": 100, "y": 180},
            {"field_name": "policy_number", "page": 0, "x": 100, "y": 210},
            {"field_name": "claim_date", "page": 0, "x": 100, "y": 270},
            {"field_name": "provider_name", "page": 0, "x": 100, "y": 300},
            {"field_name": "diagnosis_code", "page": 0, "x": 100, "y": 330},
            {"field_name": "amount_claimed", "page": 0, "x": 100, "y": 360},
            {"field_name": "signature", "page": 0, "x": 100, "y": 450},
        ]
    },
    "medical": {
        "form_type": "medical",
        "fields": [
            {"field_name": "patient_name", "page": 0, "x": 100, "y": 150},
            {"field_name": "date_of_birth", "page": 0, "x": 100, "y": 180},
            {"field_name": "insurance_id", "page": 0, "x": 100, "y": 210},
            {"field_name": "visit_date", "page": 0, "x": 100, "y": 270},
            {"field_name": "doctor_name", "page": 0, "x": 100, "y": 300},
            {"field_name": "icd10_code", "page": 0, "x": 100, "y": 330},
            {"field_name": "total_charges", "page": 0, "x": 100, "y": 360},
            {"field_name": "patient_signature", "page": 0, "x": 100, "y": 450},
        ]
    },
    "dmv": {
        "form_type": "dmv",
        "fields": [
            {"field_name": "applicant_name", "page": 0, "x": 100, "y": 150},
            {"field_name": "date_of_birth", "page": 0, "x": 100, "y": 180},
            {"field_name": "license_number", "page": 0, "x": 100, "y": 210},
            {"field_name": "vehicle_vin", "page": 0, "x": 100, "y": 270},
            {"field_name": "vehicle_year", "page": 0, "x": 100, "y": 300},
            {"field_name": "vehicle_make", "page": 0, "x": 100, "y": 330},
            {"field_name": "registration_fee", "page": 0, "x": 100, "y": 360},
            {"field_name": "applicant_signature", "page": 0, "x": 100, "y": 450},
        ]
    }
}


@router.get("/forms/templates")
async def get_form_templates(
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Get available form templates for demo.
    """
    return {
        "templates": [
            {"id": k, "name": v["form_type"].replace("_", " ").title(), "fields": len(v["fields"])}
            for k, v in DEMO_FORMS.items()
        ]
    }


@router.post("/forms/start")
async def start_form_fill(
    request: dict,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Start a form fill session.
    """
    form_type = request.get("form_type")

    if form_type not in DEMO_FORMS:
        raise HTTPException(status_code=400, detail="Invalid form type")

    template = DEMO_FORMS[form_type]

    session = FormFillSession(
        id=f"ffs_{uuid.uuid4().hex[:24]}",
        user_id=user_id,
        form_type=form_type,
        field_map_json={f["field_name"]: {"page": f["page"], "x": f["x"], "y": f["y"]} for f in template["fields"]},
    )
    db.add(session)
    db.flush()

    write_audit_entry(
        db=db,
        user_id=user_id,
        action="FORM_FILL",
        payload={"session_id": session.id, "form_type": form_type, "action": "started"},
    )

    db.commit()

    return {
        "id": session.id,
        "form_type": form_type,
        "fields": template["fields"],
    }


@router.get("/forms/{session_id}")
async def get_form_session(
    session_id: str,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Get form fill session details.
    """
    session = db.query(FormFillSession).filter(
        FormFillSession.id == session_id,
        FormFillSession.user_id == user_id
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Form session not found")

    template = DEMO_FORMS.get(session.form_type, {})

    return {
        "id": session.id,
        "form_type": session.form_type,
        "fields": template.get("fields", []),
        "field_map": session.field_map_json,
        "created_at": session.created_at.isoformat() if session.created_at else None,
    }


@router.post("/forms/{session_id}/complete")
async def complete_form_fill(
    session_id: str,
    request: dict,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Complete form fill session with field values.
    """
    session = db.query(FormFillSession).filter(
        FormFillSession.id == session_id,
        FormFillSession.user_id == user_id
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Form session not found")

    field_values = request.get("field_values", {})
    if not isinstance(field_values, dict):
        raise HTTPException(status_code=400, detail="field_values must be an object")
    session.status = "completed"

    write_audit_entry(
        db=db,
        user_id=user_id,
        action="FORM_FILL",
        payload={
            "session_id": session_id,
            "form_type": session.form_type,
            "action": "completed",
            "field_names": sorted(str(key) for key in field_values),
        },
    )

    db.commit()

    return {
        "status": "completed",
        "session_id": session_id,
    }


@router.post("/forms/extract-vision")
async def extract_form_vision(
    request: dict,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    if not settings.OPENAI_API_KEY:
        raise HTTPException(status_code=503, detail="GPT-4o Vision is not configured. Continue with profile autofill and manual editing.")
    encoded = request.get("pdf_base64")
    if not isinstance(encoded, str):
        raise HTTPException(status_code=400, detail="Provide a PDF as pdf_base64")
    if len(encoded) > 14_000_000:
        raise HTTPException(status_code=413, detail="PDF exceeds the 10 MB upload limit")
    try:
        pdf_bytes = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="PDF data is not valid base64")
    if not pdf_bytes.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Uploaded file is not a PDF")
    form_type = request.get("form_type")
    template = DEMO_FORMS.get(form_type)
    if not template:
        raise HTTPException(status_code=400, detail="Invalid form type")
    allowed_fields = [item["field_name"] for item in template["fields"]]
    try:
        from openai import AsyncOpenAI
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="Install the optional OpenAI SDK to enable PDF vision extraction.") from exc
    client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)
    try:
        response = await client.responses.create(
            model="gpt-4o",
            input=[{
                "role": "user",
                "content": [
                    {"type": "input_file", "filename": request.get("file_name") or "form.pdf", "file_data": f"data:application/pdf;base64,{encoded}"},
                    {"type": "input_text", "text": "Extract only values explicitly present in this form for these field names: " + ", ".join(allowed_fields) + ". Return JSON with a fields array. Each item must have field_name, value, confidence. Do not infer missing personal data; leave missing values empty and use confidence 0."},
                ],
            }],
            text={"format": {"type": "json_object"}},
        )
        parsed = json.loads(response.output_text)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Vision extraction failed; continue with manual or profile autofill") from exc
    candidates = parsed.get("fields", [])
    if not isinstance(candidates, list):
        raise HTTPException(status_code=502, detail="Vision response did not contain a fields array")
    fields = []
    for item in candidates:
        if not isinstance(item, dict) or item.get("field_name") not in allowed_fields:
            continue
        value = item.get("value", "")
        if not isinstance(value, str):
            value = str(value)
        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence", 0))))
        except (TypeError, ValueError):
            confidence = 0.0
        fields.append({"field_name": item["field_name"], "value": value[:1000], "confidence": confidence, "source": "vision"})
    write_audit_entry(db, user_id, "FORM_VISION_EXTRACT", {"form_type": form_type, "field_names": [field["field_name"] for field in fields]})
    db.commit()
    return {"fields": fields}
