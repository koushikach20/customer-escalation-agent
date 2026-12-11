"""Interpret attachment markers in verified delivery records."""

from typing import Literal

from domain.refunds.contracts import Shipment, ShipmentStatus

DamagePhotoStatus = Literal["attached", "not_attached", "unknown"]


def recorded_damage_photo(shipment: Shipment) -> DamagePhotoStatus:
    """Read the attachment marker of the latest damage report on the shipment."""
    report = max(
        (event for event in shipment.events if event.status == ShipmentStatus.DAMAGE_REPORTED),
        key=lambda event: event.ts, default=None,
    )
    if report is None or not report.note:
        return "unknown"
    markers = {part.strip(" .").casefold() for part in report.note.split(";")}
    if "no photo" in markers:
        return "not_attached"
    if "photo attached" in markers:
        return "attached"
    return "unknown"
