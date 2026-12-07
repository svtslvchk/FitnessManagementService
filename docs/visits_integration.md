# Visits (B) integrated with membership usage (A + C)

**Source:** `feature/membership-integration` merged into `feature/visits`.

## Routes

- `POST /api/v1/visits/{booking_id}/check-in` — admin or trainer assigned to the session. Returns `VisitReadSchema`. Calls `MembershipUsageService.register_check_in(booking_id, actor_id)` within B's `UnitOfWork`. A's `public.register_membership_check_in(uuid, uuid)` atomically updates the booking to `attended`, writes the `visits` row and debits one membership visit via `public.debit_membership_visit(uuid)`.
- `POST /api/v1/visits/{booking_id}/no-show` — admin or assigned trainer. Returns `ClassBookingReadSchema`. After session end, B locks owner → session → membership → booking and writes `no_show`, then calls A's `MembershipUsageService.write_off_visit(booking_id)`. Both changes commit together; failures roll back status and ledger.
- `GET /api/v1/visits/{booking_id}` — reads a check-in record for its client, assigned trainer or admin; no-show intentionally has no `visits` record.

The booking retains its original `membership_id`. All debits/credits and `membership_usage` writes remain A/C-owned, and B never updates `memberships.visits_left`. The first debit for a booking reduces the balance by exactly one; repeated identical requests do not create an additional debit. A's compensation API still preserves the initial debit and does not change the booking status.

## Migration dependency

**No new Alembic migration is necessary for this B module.** A/C's `d34ca9a40914_add_membership_check_in.py` already grants read access to `visits` and creates the security-definer check-in function. The existing `b006` permits status updates on `class_bookings`. Creating the earlier draft migration `b007b007b007` would incorrectly fork the Alembic graph and grant unnecessary direct `INSERT` access on `visits`.

Apply the A/C migrations using `fitness_migrator` (not `fitness_app`) after confirming exactly one Alembic head. The new SQL function registers check-in only near the session start until its end (from 15 minutes before start); no-show is allowed only after the session finishes. Do not expect a successful check-in for future classes outside this window.

## Validation

- Targeted mock tests: `pytest -q tests/test_visit_service_unit.py`
- DB integration tests: `pytest -q tests/test_visit_integration.py` against dedicated `*_test` database; set `TEST_DATABASE_URL` and matching owner `DATABASE_URL` (see project test instructions)
- Full suite: `pytest -q`
- Real Swagger flow: buy membership → book suitable session → check-in during session or mark no-show after end → verify one debit in usage history and one lower `visits_left` → repeat request and confirm no duplicate

Do not create a fake completed check-in directly in the public application database to avoid bypassing real attendance checks. Tests with past/near-current sessions should use the dedicated test database and existing seed helpers.
