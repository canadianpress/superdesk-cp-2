from superdesk import get_resource_service
from superdesk.signals import item_publish_async

import cp

DISTRIBUTION_SWAP_MAP = {cp.PRINT: cp.PRINT_BROADCAST, cp.PRINT_BROADCAST: cp.PRINT}


async def get_distribution_subject(qcode: str) -> dict | None:
    """Return the distribution for ``qcode``, or ``None``."""
    distributions = await get_resource_service("vocabularies").get_items_async(
        cp.DISTRIBUTION, qcode=qcode
    )
    return next(iter(distributions), None)


def replace_distribution_subject(item: dict, distribution: dict) -> None:
    """Replace the item's distribution with ``distribution``."""
    subjects = item.get("subject") or []
    item["subject"] = [
        subject for subject in subjects if subject.get("scheme") != cp.DISTRIBUTION
    ]
    item["subject"].append(distribution)


async def set_distribution_on_publish(item, updates):
    """
    Swap the distribution on an item before it is published.

    - If ``isBroadcastUpdated`` is truthy, for a ``cp.PRINT`` item distribution is swapped to ``cp.PRINT_BROADCAST``.
    - If ``isBroadcastUpdated`` is falsy, for a ``cp.PRINT_BROADCAST`` item distribution is swapped to ``cp.PRINT``.
    """
    subjects = updates.get("subject", item.get("subject")) or []
    distribution = next(
        (subject for subject in subjects if subject.get("scheme") == cp.DISTRIBUTION),
        {},
    )
    is_broadcast_updated = item.get("extra", {}).get("isBroadcastUpdated", False)
    source_qcode = cp.PRINT if is_broadcast_updated else cp.PRINT_BROADCAST

    if distribution.get("qcode") != source_qcode:
        return

    target_qcode = DISTRIBUTION_SWAP_MAP[source_qcode]
    target_distribution = await get_distribution_subject(target_qcode)
    if target_distribution is None:
        return

    item["subject"] = subjects
    replace_distribution_subject(item, target_distribution)
    updates["subject"] = item["subject"]


def init_app(app):
    item_publish_async.connect(set_distribution_on_publish)
