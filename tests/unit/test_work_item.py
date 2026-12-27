import asyncio

import pytest

from sloshield.admission.work_item import WorkItem, WorkItemState


@pytest.mark.parametrize(
    "outcome",
    [WorkItemState.GRANTED, WorkItemState.CANCELLED, WorkItemState.EXPIRED],
)
async def test_work_item_leaves_the_queue_exactly_once(outcome: WorkItemState) -> None:
    item = WorkItem("tenant", "request", 1.0, asyncio.get_running_loop().create_future())

    item.transition(outcome)
    for later in WorkItemState:
        with pytest.raises(RuntimeError):
            item.transition(later)

    assert item.state is outcome
