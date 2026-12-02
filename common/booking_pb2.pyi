from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class OrderStatus(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    ORDER_STATUS_UNSPECIFIED: _ClassVar[OrderStatus]
    CREATED: _ClassVar[OrderStatus]
    PAYMENT_PENDING: _ClassVar[OrderStatus]
    PAID: _ClassVar[OrderStatus]
    TICKETED: _ClassVar[OrderStatus]
    PAYMENT_FAILED: _ClassVar[OrderStatus]
    EXPIRED: _ClassVar[OrderStatus]
    REFUNDED: _ClassVar[OrderStatus]

class SeatEventType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    SEAT_EVENT_TYPE_UNSPECIFIED: _ClassVar[SeatEventType]
    SEAT_HELD: _ClassVar[SeatEventType]
    SEAT_RELEASED: _ClassVar[SeatEventType]
    SEAT_SOLD: _ClassVar[SeatEventType]

class ReleaseReason(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    RELEASE_REASON_UNSPECIFIED: _ClassVar[ReleaseReason]
    RELEASE_CANCELLED: _ClassVar[ReleaseReason]
    RELEASE_EXPIRED: _ClassVar[ReleaseReason]
    RELEASE_EXPIRED_TAKEOVER: _ClassVar[ReleaseReason]
    RELEASE_PAYMENT_FAILED: _ClassVar[ReleaseReason]
    RELEASE_REFUND: _ClassVar[ReleaseReason]
ORDER_STATUS_UNSPECIFIED: OrderStatus
CREATED: OrderStatus
PAYMENT_PENDING: OrderStatus
PAID: OrderStatus
TICKETED: OrderStatus
PAYMENT_FAILED: OrderStatus
EXPIRED: OrderStatus
REFUNDED: OrderStatus
SEAT_EVENT_TYPE_UNSPECIFIED: SeatEventType
SEAT_HELD: SeatEventType
SEAT_RELEASED: SeatEventType
SEAT_SOLD: SeatEventType
RELEASE_REASON_UNSPECIFIED: ReleaseReason
RELEASE_CANCELLED: ReleaseReason
RELEASE_EXPIRED: ReleaseReason
RELEASE_EXPIRED_TAKEOVER: ReleaseReason
RELEASE_PAYMENT_FAILED: ReleaseReason
RELEASE_REFUND: ReleaseReason

class HoldRequest(_message.Message):
    __slots__ = ("trip_id", "wagon_no", "seats", "user_id")
    TRIP_ID_FIELD_NUMBER: _ClassVar[int]
    WAGON_NO_FIELD_NUMBER: _ClassVar[int]
    SEATS_FIELD_NUMBER: _ClassVar[int]
    USER_ID_FIELD_NUMBER: _ClassVar[int]
    trip_id: int
    wagon_no: int
    seats: _containers.RepeatedScalarFieldContainer[int]
    user_id: int
    def __init__(self, trip_id: _Optional[int] = ..., wagon_no: _Optional[int] = ..., seats: _Optional[_Iterable[int]] = ..., user_id: _Optional[int] = ...) -> None: ...

class HoldResponse(_message.Message):
    __slots__ = ("hold_id", "order_id", "trip_id", "wagon_no", "seats", "expires_at_ms", "amount_kop", "replayed")
    HOLD_ID_FIELD_NUMBER: _ClassVar[int]
    ORDER_ID_FIELD_NUMBER: _ClassVar[int]
    TRIP_ID_FIELD_NUMBER: _ClassVar[int]
    WAGON_NO_FIELD_NUMBER: _ClassVar[int]
    SEATS_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_MS_FIELD_NUMBER: _ClassVar[int]
    AMOUNT_KOP_FIELD_NUMBER: _ClassVar[int]
    REPLAYED_FIELD_NUMBER: _ClassVar[int]
    hold_id: str
    order_id: str
    trip_id: int
    wagon_no: int
    seats: _containers.RepeatedScalarFieldContainer[int]
    expires_at_ms: int
    amount_kop: int
    replayed: bool
    def __init__(self, hold_id: _Optional[str] = ..., order_id: _Optional[str] = ..., trip_id: _Optional[int] = ..., wagon_no: _Optional[int] = ..., seats: _Optional[_Iterable[int]] = ..., expires_at_ms: _Optional[int] = ..., amount_kop: _Optional[int] = ..., replayed: _Optional[bool] = ...) -> None: ...

class Passenger(_message.Message):
    __slots__ = ("seat_no", "name")
    SEAT_NO_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    seat_no: int
    name: str
    def __init__(self, seat_no: _Optional[int] = ..., name: _Optional[str] = ...) -> None: ...

class PayRequest(_message.Message):
    __slots__ = ("trip_id", "order_id", "passengers")
    TRIP_ID_FIELD_NUMBER: _ClassVar[int]
    ORDER_ID_FIELD_NUMBER: _ClassVar[int]
    PASSENGERS_FIELD_NUMBER: _ClassVar[int]
    trip_id: int
    order_id: str
    passengers: _containers.RepeatedCompositeFieldContainer[Passenger]
    def __init__(self, trip_id: _Optional[int] = ..., order_id: _Optional[str] = ..., passengers: _Optional[_Iterable[_Union[Passenger, _Mapping]]] = ...) -> None: ...

class Ticket(_message.Message):
    __slots__ = ("ticket_id", "wagon_no", "seat_no", "passenger_name", "price_kop")
    TICKET_ID_FIELD_NUMBER: _ClassVar[int]
    WAGON_NO_FIELD_NUMBER: _ClassVar[int]
    SEAT_NO_FIELD_NUMBER: _ClassVar[int]
    PASSENGER_NAME_FIELD_NUMBER: _ClassVar[int]
    PRICE_KOP_FIELD_NUMBER: _ClassVar[int]
    ticket_id: str
    wagon_no: int
    seat_no: int
    passenger_name: str
    price_kop: int
    def __init__(self, ticket_id: _Optional[str] = ..., wagon_no: _Optional[int] = ..., seat_no: _Optional[int] = ..., passenger_name: _Optional[str] = ..., price_kop: _Optional[int] = ...) -> None: ...

class PayResponse(_message.Message):
    __slots__ = ("order_id", "status", "tickets")
    ORDER_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    TICKETS_FIELD_NUMBER: _ClassVar[int]
    order_id: str
    status: OrderStatus
    tickets: _containers.RepeatedCompositeFieldContainer[Ticket]
    def __init__(self, order_id: _Optional[str] = ..., status: _Optional[_Union[OrderStatus, str]] = ..., tickets: _Optional[_Iterable[_Union[Ticket, _Mapping]]] = ...) -> None: ...

class ErrorResponse(_message.Message):
    __slots__ = ("code", "message", "retry_after_s", "unavailable_seats")
    CODE_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    RETRY_AFTER_S_FIELD_NUMBER: _ClassVar[int]
    UNAVAILABLE_SEATS_FIELD_NUMBER: _ClassVar[int]
    code: str
    message: str
    retry_after_s: int
    unavailable_seats: _containers.RepeatedScalarFieldContainer[int]
    def __init__(self, code: _Optional[str] = ..., message: _Optional[str] = ..., retry_after_s: _Optional[int] = ..., unavailable_seats: _Optional[_Iterable[int]] = ...) -> None: ...

class SeatEvent(_message.Message):
    __slots__ = ("event_id", "type", "trip_id", "wagon_no", "seats", "seat_class", "hold_id", "reason", "occurred_at_ms", "dc")
    EVENT_ID_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    TRIP_ID_FIELD_NUMBER: _ClassVar[int]
    WAGON_NO_FIELD_NUMBER: _ClassVar[int]
    SEATS_FIELD_NUMBER: _ClassVar[int]
    SEAT_CLASS_FIELD_NUMBER: _ClassVar[int]
    HOLD_ID_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    OCCURRED_AT_MS_FIELD_NUMBER: _ClassVar[int]
    DC_FIELD_NUMBER: _ClassVar[int]
    event_id: int
    type: SeatEventType
    trip_id: int
    wagon_no: int
    seats: _containers.RepeatedScalarFieldContainer[int]
    seat_class: str
    hold_id: str
    reason: ReleaseReason
    occurred_at_ms: int
    dc: str
    def __init__(self, event_id: _Optional[int] = ..., type: _Optional[_Union[SeatEventType, str]] = ..., trip_id: _Optional[int] = ..., wagon_no: _Optional[int] = ..., seats: _Optional[_Iterable[int]] = ..., seat_class: _Optional[str] = ..., hold_id: _Optional[str] = ..., reason: _Optional[_Union[ReleaseReason, str]] = ..., occurred_at_ms: _Optional[int] = ..., dc: _Optional[str] = ...) -> None: ...
