"""Plan one trip against the real public services and print a summary. Not part of the test suite.

$env:PROVIDER_SYSTEM_CERTS="true"   # only if your network inspects HTTPS
python apps/api/scripts/live_plan.py "Plan a trip from Raipur to Varanasi by road for 7 days"
"""

import asyncio
import sys
import time

from pathik.adapters.providers.live import LiveProviders
from pathik.application.route_planner import DoneEvent, StepEvent, plan_route
from pathik.core.config import Settings
from pathik.domain.route_request import parse_route_request


async def main(text: str) -> None:
    request = parse_route_request(text, None)
    if request is None:
        raise SystemExit("could not read a trip from that text")
    providers = LiveProviders(Settings())
    started = time.monotonic()
    try:
        async for event in plan_route(request, providers):
            elapsed = time.monotonic() - started
            if isinstance(event, StepEvent):
                print(f"[{elapsed:5.1f}s] {event.label}")
            elif isinstance(event, DoneEvent):
                plan = event.plan
                print(f"[{elapsed:5.1f}s] done: {plan.itinerary.title}")
                for day in plan.itinerary.days:
                    names = " > ".join(stop.name for stop in day.stops)
                    print(f"  day {day.day_number}: {names}")
                print(f"  total {plan.extras.total_inr}, warnings: {list(plan.itinerary.warnings)}")
    finally:
        await providers.aclose()


if __name__ == "__main__":
    asyncio.run(main(" ".join(sys.argv[1:]) or "from Raipur to Varanasi by road for 7 days"))
