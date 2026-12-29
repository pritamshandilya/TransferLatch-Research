"""Time worker start through readiness on a growing disposable, signed ledger."""

from time import perf_counter

from test_trust import Trust
from transferlatch.payment import Payment


def main():
    fixture = Trust()
    fixture.setUp()
    try:
        live = fixture.live()
        # Only the disposable data generator skips fsync. The timed worker opens
        # its own normal connection with default durability.
        fixture.db.execute("PRAGMA synchronous=OFF")
        for n in range(1, 10001):
            fixture.p = Payment("buyer", "shop", n, "EUR")
            _, events = fixture.prepare(live)
            for event in events:
                result = live.accept(event.encode())
            if result != "settled":
                raise RuntimeError(result)
            if n in (100, 1000, 10000):
                count = fixture.db.execute(
                    "SELECT count(*) FROM settlements"
                ).fetchone()[0]
                if count != n:
                    raise RuntimeError(count)
                start = perf_counter()
                with fixture.start():
                    print(n, perf_counter() - start, flush=True)
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
