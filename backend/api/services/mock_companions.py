from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock
from uuid import UUID

from ulid import ULID

from api.mocks import store
from api.schemas import companions as schema
from api.schemas.chat import RoomFilter
from api.services import companion_rules as rules
from api.services import mock_chat, mock_friends
from api.services.friends import blocked


@dataclass
class Post:
    post_id: str
    festival_id: str
    author_id: str
    room_id: str
    meet_at: datetime
    capacity: int
    age_pref: schema.AgePreference | None
    gender_pref: schema.GenderPreference
    memo: str | None
    status: schema.PostStatus = "open"
    approved_count: int = 0
    recruitment_closed: bool = False
    ended_at: datetime | None = None
    members: set[str] = field(default_factory=set)
    place: schema.MeetingPlaceDetail | None = None
    hidden: bool = False


@dataclass
class Application:
    application_id: str
    applicant_id: str
    post_id: str
    message: str | None
    created_at: datetime
    status: schema.ApplicationStatus = "pending"


class MemoryCompanions:
    """Redis 연동 전 한 프로세스에서 사용하는 동행 저장소."""

    def __init__(self):
        self.lock = Lock()
        self.posts: dict[str, Post] = {}
        self.applications: dict[str, Application] = {}

    def maintenance(self, now: datetime) -> None:
        auto_end = rules.auto_end_after()
        expired = set()
        for post in self.posts.values():
            if post.status in {"open", "full"} and post.meet_at + auto_end <= now:
                post.status = "ended"
                post.ended_at = post.meet_at + auto_end
                mock_chat.mock_rooms.finish_companion_room(post.room_id, post.ended_at)
            if post.ended_at is not None and post.ended_at + rules.RETENTION <= now:
                post.memo = None
                post.place = None
                expired.add(post.post_id)
        for application in self.applications.values():
            if application.post_id in expired:
                application.message = None

    def get_post(self, post_id: str) -> Post:
        post = self.posts.get(post_id)
        if post is None:
            raise rules.not_found()
        return post

    def list_chat_rooms(self, user_id: UUID, selected: RoomFilter) -> list[dict]:
        with self.lock:
            rooms = mock_chat.mock_rooms.list_rooms(user_id, selected)
            companion_rooms = {room["room_id"]: room for room in rooms if room["room_type"] == "companion"}
            for post in self.posts.values():
                room = companion_rooms.get(post.room_id)
                if room is None or (post.hidden and post.author_id != str(user_id)):
                    continue
                festival = store.get_public_mock_festival(post.festival_id)
                room["festival_name"] = festival.name if festival else None
                room["meet_at"] = post.meet_at
                if room["my_status"] == "joined":
                    room["companion_post_id"] = post.post_id
                    room["can_edit_meeting_place"] = (
                        post.author_id == str(user_id) and room["status"] == "active" and post.status in {"open", "full"}
                    )
            return rooms

    def validate_meeting(self, festival_id: str, meet_at: datetime, now: datetime) -> None:
        festival = store.get_public_mock_festival(festival_id)
        if festival is None:
            raise rules.festival_not_found()
        rules.validate_meeting(meet_at, festival.start_date, festival.end_date, now)

    def user(self, user_id: str) -> store.MockUser | None:
        with store.auth_lock:
            return next((user for user in store.users_by_email.values() if user.user_id == user_id), None)

    def item(self, post: Post) -> schema.PostItem:
        author = self.user(post.author_id)
        return schema.PostItem(
            post_id=post.post_id, author_display_name=author.display_name if author else None,
            meet_at=post.meet_at, capacity=post.capacity, approved_count=post.approved_count,
            age_pref=post.age_pref, gender_pref=post.gender_pref, memo=post.memo, status=post.status,
        )


class MockCompanions:
    def __init__(self, memory: MemoryCompanions, actor_id: str | None):
        self.memory = memory
        self.actor_id = actor_id

    def list_posts(self, festival_id: str, status: schema.PostStatus, page: int) -> schema.PostList:
        if store.get_public_mock_festival(festival_id) is None:
            raise rules.festival_not_found()
        rows = [
            post for post in self.memory.posts.values()
            if post.festival_id == festival_id and post.status == status
            and (not post.hidden or post.author_id == self.actor_id)
        ]
        rows.sort(key=lambda post: (post.meet_at, post.post_id))
        offset = (page - 1) * rules.PAGE_SIZE
        return schema.PostList(items=[self.memory.item(post) for post in rows[offset:offset + rules.PAGE_SIZE]])

    def list_post_feed(
        self,
        festival_id: str | None,
        q: str | None,
        status: schema.PostStatus | None,
        page: int,
        page_size: int,
    ) -> schema.FeedPostList:
        term = q.strip().casefold() if q is not None else ""
        rows: list[tuple[Post, store.MockFestival]] = []
        # DB와 같은 최신 작성순: 메모리 저장 순서(작성 순서)를 거꾸로 읽는다.
        for post in reversed(list(self.memory.posts.values())):
            festival = store.get_public_mock_festival(post.festival_id)
            if festival is None or (post.hidden and post.author_id != self.actor_id):
                continue
            if festival_id is not None and post.festival_id != festival_id:
                continue
            if status is not None and post.status != status:
                continue
            if term and term not in festival.name.casefold() and term not in (festival.venue_name or "").casefold():
                continue
            rows.append((post, festival))
        total = len(rows)
        offset = (page - 1) * page_size
        items = [
            schema.FeedPostItem(
                **self.memory.item(post).model_dump(),
                festival_id=post.festival_id,
                festival_name=festival.name,
                festival_image_url=festival.image_url,
                festival_thumbnail_url=festival.thumbnail_url,
                festival_image_credit=festival.image_credit,
                festival_venue_name=festival.venue_name,
                festival_region_code=festival.region_code,
            )
            for post, festival in rows[offset:offset + page_size]
        ]
        return schema.FeedPostList(items=items, total=total, page=page, page_size=page_size)

    def get_post(self, post_id: str) -> schema.PostDetail:
        post = self.memory.get_post(post_id)
        if post.hidden and post.author_id != self.actor_id:
            raise rules.not_found()
        latest = next((
            row for row in reversed(self.memory.applications.values())
            if row.post_id == post_id and row.applicant_id == self.actor_id
        ), None)
        return schema.PostDetail(
            **self.memory.item(post).model_dump(),
            my_application_status=latest.status if latest else None,
            room_id=post.room_id if self.actor_id in post.members else None,
        )

    def own_post(self, post_id: str) -> Post:
        post = self.memory.get_post(post_id)
        if post.author_id != self.actor_id:
            raise rules.forbidden()
        return post

    def create_post(self, request: schema.PostCreate) -> schema.PostCreated:
        assert self.actor_id is not None
        post_id = rules.companion_post_id(self.actor_id, request.submission_id)
        previous = self.memory.posts.get(post_id)
        if previous is not None and previous.author_id == self.actor_id:
            return schema.PostCreated(post_id=post_id, room_id=previous.room_id)

        self.memory.validate_meeting(request.festival_id, request.meet_at, rules.now_utc())
        room_id = mock_chat.mock_rooms.create_companion_room(post_id, UUID(self.actor_id))
        self.memory.posts[post_id] = Post(
            **request.model_dump(exclude={"submission_id"}), post_id=post_id,
            room_id=room_id, author_id=self.actor_id,
            members={self.actor_id},
        )
        return schema.PostCreated(post_id=post_id, room_id=room_id)

    def update_post(self, post_id: str, request: schema.PostUpdate) -> schema.PostChanged:
        post = self.own_post(post_id)
        now = rules.now_utc()
        rules.require_active(post.status, post.meet_at, now)
        if request.meet_at is not None:
            self.memory.validate_meeting(post.festival_id, request.meet_at, now)
        capacity = request.capacity if request.capacity is not None else post.capacity
        status = rules.edited_status(capacity, post.approved_count, post.recruitment_closed)
        for column, value in request.model_dump(exclude_unset=True).items():
            setattr(post, column, value)
        post.status = status
        return schema.PostChanged(post_id=post_id, status=status)

    def create_application(self, post_id: str, request: schema.ApplicationCreate) -> schema.ApplicationCreated:
        assert self.actor_id is not None
        post = self.memory.get_post(post_id)
        if post.hidden and post.author_id != self.actor_id:
            raise rules.not_found()
        rules.check_application(post.author_id, self.actor_id, post.status)
        # Mock friend changes and these writes share the same lock.
        with store.auth_lock:
            if mock_friends.store.is_blocked(UUID(self.actor_id), UUID(post.author_id)):
                raise blocked()
            if any(
                row.post_id == post_id and row.applicant_id == self.actor_id and row.status != "cancelled"
                for row in self.memory.applications.values()
            ):
                raise rules.application_exists()
            application_id = "cap_" + str(ULID())
            self.memory.applications[application_id] = Application(
                application_id, self.actor_id, post_id, request.message, rules.now_utc(),
            )
            mock_chat.mock_rooms.notify(UUID(post.author_id), "companion_applied", "companion_application", application_id)
            return schema.ApplicationCreated(application_id=application_id)

    def list_applications(
        self, post_id: str, status: schema.VisibleApplicationStatus | None,
    ) -> schema.ApplicationList:
        self.own_post(post_id)
        year = rules.now_utc().astimezone(rules.KST).year
        items = []
        for row in self.memory.applications.values():
            if row.post_id != post_id or row.status not in {"pending", "approved"} or status not in {None, row.status}:
                continue
            user = self.memory.user(row.applicant_id)
            items.append(schema.ApplicationItem(
                application_id=row.application_id,
                applicant_display_name=user.display_name if user else None,
                applicant_age=year - user.birth_year if user else None,
                applicant_gender=user.gender if user else None,
                message=row.message, status=row.status, created_at=row.created_at,
            ))
        return schema.ApplicationList(items=items)

    def decide_application(self, application_id: str, action: schema.ApplicationAction) -> schema.ApplicationChanged:
        row = self.memory.applications.get(application_id)
        if row is None:
            raise rules.not_found()
        post = self.memory.get_post(row.post_id)
        actor = row.applicant_id if action == "cancel" else post.author_id
        if actor != self.actor_id:
            raise rules.forbidden()
        rules.require_pending(row.status)
        status = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}[action]
        with store.auth_lock:
            if action == "approve":
                if mock_friends.store.is_blocked(UUID(post.author_id), UUID(row.applicant_id)):
                    raise blocked()
                rules.require_active(post.status, post.meet_at, rules.now_utc())
                rules.require_approval_slot(post.status, post.approved_count, post.capacity)
                mock_chat.mock_rooms.add_member(post.room_id, UUID(row.applicant_id))
                post.approved_count += 1
                post.status = rules.edited_status(post.capacity, post.approved_count, post.recruitment_closed)
                post.members.add(row.applicant_id)
            row.status = status
            if action != "cancel":
                mock_chat.mock_rooms.notify(UUID(row.applicant_id), f"companion_{status}",
                                            "companion_application", application_id)
            return schema.ApplicationChanged(application_id=application_id, status=status, post_status=post.status)

    def set_meeting_place(self, post_id: str, request: schema.MeetingPlace) -> schema.MeetingPlaceUpdated:
        post = self.memory.get_post(post_id)
        if post.hidden and post.author_id != self.actor_id:
            raise rules.not_found()
        if self.actor_id != post.author_id:
            raise rules.forbidden()
        room_status, denied = mock_chat.mock_rooms.room_access(UUID(self.actor_id), post.room_id)
        if denied:
            raise rules.forbidden()
        now = rules.now_utc()
        rules.require_active(post.status, post.meet_at, now)
        if room_status != "active":
            raise rules.post_closed()
        values = request.model_dump()
        rooms = mock_chat.mock_rooms
        with store.auth_lock, rooms.lock:
            current_status, denied = rooms._access(post.room_id, UUID(self.actor_id))
            if denied:
                raise rules.forbidden()
            if current_status != "active":
                raise rules.post_closed()
            if post.place is not None and post.place.model_dump(exclude={"updated_at"}) == values:
                return schema.MeetingPlaceUpdated(post_id=post_id, updated_at=post.place.updated_at)
            room = rooms.rooms[post.room_id]
            timestamp = mock_chat.now()
            post.place = schema.MeetingPlaceDetail(**values, updated_at=now)
            room.messages.append({
                "message_id": next(rooms.ids), "seq": len(room.messages) + 1,
                "sender_id": None, "msg_type": "system", "body": "만남 장소가 변경됐어요.",
                "created_at": timestamp,
            })
            for user in store.users_by_email.values():
                if user.disabled or user.user_id == post.author_id:
                    continue
                user_id = UUID(user.user_id)
                member = room.members.get(user_id)
                if member is not None and member.status == "joined":
                    rooms._add_notification(user_id, "meeting_place_changed", "companion_post", post_id, timestamp)
        return schema.MeetingPlaceUpdated(post_id=post_id, updated_at=now, notified_room=post.room_id)

    def get_meeting_place(self, post_id: str) -> schema.MeetingPlaceDetail | schema.MeetingPlaceUndecided:
        post = self.memory.get_post(post_id)
        if self.actor_id not in post.members:
            raise rules.forbidden()
        return post.place or schema.MeetingPlaceUndecided()

    def change_post(self, post_id: str, action: schema.PostAction) -> schema.PostChanged:
        post = self.own_post(post_id)
        now = rules.now_utc()
        post.status = rules.post_action_status(action, post.status, post.meet_at, now)
        if action == "close":
            post.recruitment_closed = True
        else:
            post.ended_at = now
            mock_chat.mock_rooms.finish_companion_room(post.room_id, now)
        return schema.PostChanged(post_id=post_id, status=post.status)
