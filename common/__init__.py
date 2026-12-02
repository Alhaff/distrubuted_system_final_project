"""Спільний пакет UZ Booking (PLAN.md, Р1).

booking_pb2.py і booking_pb2.pyi згенеровано з contracts/booking.proto командою `make proto`
(grpcio-tools з .venv). Згенеровані файли лежать у git: образи сервісів лише копіюють common/,
protoc у Dockerfile не потрібен. Після зміни booking.proto: `make proto` і коміт разом з контрактом.
Runtime protobuf у requirements сервісу має бути не старішим за версію gencode (див. заголовок booking_pb2.py).
"""
