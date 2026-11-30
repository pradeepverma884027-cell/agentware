from fastapi import Depends
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.security import get_current_user_id, get_current_user


# Re-export for convenience
get_db = get_db
get_current_user_id = get_current_user_id
get_current_user = get_current_user