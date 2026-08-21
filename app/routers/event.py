from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from db.database import get_db
from dependencies.auth import get_current_active_user
from models import Event, EventStaff, EventStaffRole, User
from schemas.event import EventCreate, EventResponse, EventUpdate
from schemas.event_staff import EventStaffCreate, EventStaffResponse

router = APIRouter(prefix="/events", tags=["Events"])


def get_event_or_404(event_id: int, db: Session) -> Event:
    event = db.query(Event).filter(Event.id == event_id, Event.is_deleted == False).first()
    if not event:
        raise HTTPException(status_code=404, detail="Sự kiện không tồn tại")
    return event


def get_membership(event_id: int, user_id: int, db: Session) -> Optional[EventStaff]:
    return db.query(EventStaff).filter(
        EventStaff.event_id == event_id,
        EventStaff.user_id == user_id
    ).first()


def require_member(event: Event, user: User, db: Session) -> EventStaff:
    membership = get_membership(event.id, user.id, db)
    if not membership:
        raise HTTPException(status_code=403, detail="Bạn không phải thành viên của sự kiện")
    return membership


def require_owner(event: Event, user: User) -> None:
    if event.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Chỉ OWNER mới có quyền thực hiện thao tác này")


@router.post("/", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
def create_event(
    data: EventCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    if data.start_date and data.end_date and data.end_date < data.start_date:
        raise HTTPException(status_code=400, detail="end_date phải lớn hơn hoặc bằng start_date")

    event = Event(
        name=data.name,
        description=data.description,
        location=data.location,
        start_date=data.start_date,
        end_date=data.end_date,
        owner_id=current_user.id,
    )
    db.add(event)
    db.flush()

    owner_staff = EventStaff(
        event_id=event.id,
        user_id=current_user.id,
        role=EventStaffRole.OWNER,
    )
    db.add(owner_staff)
    db.commit()
    db.refresh(event)
    return event


@router.get("/", response_model=List[EventResponse])
def list_events(
    search: Optional[str] = Query(None, max_length=255),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    query = (
        db.query(Event)
        .join(EventStaff, EventStaff.event_id == Event.id)
        .filter(
            EventStaff.user_id == current_user.id,
            Event.is_deleted == False,
        )
    )

    if search:
        query = query.filter(Event.name.ilike(f"%{search.strip()}%"))

    return query.order_by(Event.created_at.desc()).all()


@router.get("/{event_id}", response_model=EventResponse)
def get_event(
    event_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    event = get_event_or_404(event_id, db)
    require_member(event, current_user, db)
    return event


@router.patch("/{event_id}", response_model=EventResponse)
def update_event(
    event_id: int,
    data: EventUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    event = get_event_or_404(event_id, db)
    require_owner(event, current_user)

    updates = data.model_dump(exclude_unset=True)
    start_date = updates.get("start_date", event.start_date)
    end_date = updates.get("end_date", event.end_date)
    if start_date and end_date and end_date < start_date:
        raise HTTPException(status_code=400, detail="end_date phải lớn hơn hoặc bằng start_date")

    for field, value in updates.items():
        setattr(event, field, value)

    db.commit()
    db.refresh(event)
    return event


@router.delete("/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event(
    event_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    event = get_event_or_404(event_id, db)
    require_owner(event, current_user)

    db.query(EventStaff).filter(EventStaff.event_id == event.id).delete(synchronize_session=False)
    db.delete(event)
    db.commit()
    return None


@router.post("/{event_id}/members", response_model=EventStaffResponse, status_code=status.HTTP_201_CREATED)
def add_member(
    event_id: int,
    data: EventStaffCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    event = get_event_or_404(event_id, db)
    require_owner(event, current_user)

    if data.user_id == event.owner_id:
        raise HTTPException(status_code=400, detail="Owner đã là thành viên của sự kiện")
    if data.role == EventStaffRole.OWNER:
        raise HTTPException(status_code=400, detail="Không thể thêm thành viên với role OWNER")

    user = db.query(User).filter(User.id == data.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User không tồn tại")
    if not user.is_active:
        raise HTTPException(status_code=400, detail="Không thể thêm tài khoản đang bị khóa")

    existing = get_membership(event.id, user.id, db)
    if existing:
        raise HTTPException(status_code=400, detail="User đã là thành viên của sự kiện")

    member = EventStaff(event_id=event.id, user_id=user.id, role=EventStaffRole.MEMBER)
    db.add(member)
    db.commit()
    db.refresh(member)
    return member


@router.get("/{event_id}/members", response_model=List[EventStaffResponse])
def list_members(
    event_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    event = get_event_or_404(event_id, db)
    require_member(event, current_user, db)

    return db.query(EventStaff).filter(EventStaff.event_id == event.id).order_by(EventStaff.joined_at).all()


@router.delete("/{event_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    event_id: int,
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    event = get_event_or_404(event_id, db)
    require_owner(event, current_user)

    member = get_membership(event.id, user_id, db)
    if not member:
        raise HTTPException(status_code=404, detail="User không phải thành viên của sự kiện")
    if member.role == EventStaffRole.OWNER or user_id == event.owner_id:
        raise HTTPException(status_code=400, detail="Không thể xóa OWNER khỏi sự kiện")

    db.delete(member)
    db.commit()
    return None
