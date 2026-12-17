# Adapter Pattern �?" Heterogeneous Biller Integration

**Owner:** P3 (Biller Integration)
**Implementation:**
[`app/modules/biller_integration/port.py`](../../app/modules/biller_integration/port.py),
[`factory.py`](../../app/modules/biller_integration/factory.py),
[`registry.py`](../../app/modules/biller_integration/registry.py),
[`adapters/`](../../app/modules/biller_integration/adapters/)
**Requirements:** FR-8, FR-13, FR-14, NFR-4, HC-3, HC-6, HC-8

---

## 1. Pattern and why it is used here

PayLink talks to billers whose interfaces have nothing in common: ElectroCo is
REST/JSON, AquaCo is legacy SOAP/XML, TopUpNet is asynchronous REST plus a
webhook callback, and NetCo (optional) exchanges daily batch CSV files. The
payment engine must not contain `if biller == "AQUACO":` branches, and adding a
provider must not edit `payments`, `wallet` or `fees`.

The Adapter pattern puts a provider-independent boundary between the domain and
each provider:

- **Target (port):** `BillerPort` plus normalized DTOs in
  `app/modules/biller_integration/port.py`.
- **Adapters:** one package per provider under `adapters/<biller>/adapter.py`.
- **Client (factory):** `BillerAdapterFactory` resolves an adapter by
  `biller_code`; `registry.py` builds the configured factory.
- **Mock providers:** in-process `BillerPort` doubles and ASGI/FastAPI mock
  servers under `mocks/` for integration tests and local development.

`PaymentService` depends only on the port and DTOs. It calls
`asyncio.wait_for(adapter.pay(...), timeout=settings.biller_timeout_seconds)`
and never imports a concrete adapter.

---

## 2. The port: `BillerPort`

```python
@runtime_checkable
class BillerPort(Protocol):
    @property
    def biller_code(self) -> str: ...
    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult: ...
    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult: ...
    async def query_status(
        self, payment_reference: str, provider_reference: str | None = None
    ) -> BillerPaymentResult: ...
    def parse_callback(
        self, raw_body: bytes, headers: Mapping[str, str]
    ) -> NormalizedCallbackEvent: ...
```

Normalization rules:

| Provider concept | Normalized value |
|---|---|
| Synchronous success / settlement | `BillerOutcome.COMPLETED` |
| Async acceptance awaiting webhook | `BillerOutcome.ACCEPTED` |
| Explicit refusal (must carry `reason` or `error_code`) | `BillerOutcome.FAILED` |
| Timeout or ambiguous transport error | `BillerOutcome.UNKNOWN` |

`BillerPaymentResult` validates that a `FAILED` result carries a reason or an
error code, so a refusal can never reach the SMS/notification layer without an
explanation. `BillerInquiryResult` rejects negative amounts and non-`EGP`
currencies. `parse_callback` on a synchronous biller raises
`BillerCallbackUnsupportedError`.

DTOs are Pydantic models with `extra="forbid"` and exact `Decimal` EGP money
(`Money`), never floats.

---

## 3. Concrete adapters

| Adapter | File | Protocol | Notes |
|---|---|---|---|
| `ElectroCoAdapter` | `adapters/electroco/adapter.py` | REST/JSON | Synchronous; optional `X-API-Key`; maps `status`/`error_code` to outcomes. |
| `AquaCoAdapter` | `adapters/aquaco/adapter.py` | SOAP/XML | Builds `soap:Envelope`; rejects DTD/ENTITY payloads; maps SOAP faults and `Status=rejected/refused/failed` to `FAILED`. |
| `TopUpNetAdapter` | `adapters/topupnet/adapter.py` | REST/JSON + webhook | Returns `ACCEPTED` and waits for callback; signature verification is fail-closed while the provider signature spec is unknown. |
| `TestBillerAdapter` | `adapters/testbiller/adapter.py` | REST/JSON | HC-8 reference extension; opt-in through `TESTBILLER_BASE_URL`. |
| `NetCoAdapter` | `adapters/netco/adapter.py` | Batch CSV | **Not implemented** (optional biller; no CSV contract in the repo). |

Cross-cutting rules enforced by the adapters:

- No adapter logs or returns card/phone/national-ID data; DTOs carry references
  and amounts only.
- XML parsing refuses `<!DOCTYPE`/`<!ENTITY` (XXE/billion-laughs defence).
- Network/timeout errors become `BillerOutcome.UNKNOWN` for `pay` (funds stay
  held) and `BillerIntegrationError` for `inquire` (no state change).
- Provider-specific enum parsing is strict; unknown statuses become `UNKNOWN`,
  never a guessed success.

### ElectroCo v2 isolation (T-27)

`adapters/electroco/v2.py` contains only contract-independent scaffolding:
`egp_to_piasters` / `piasters_to_egp` (via `Money`), an
`ElectroCoRequestSigner` interface with a fail-closed
`UnconfiguredElectroCoSigner`, and a selector `build_electroco_adapter`.
The official v2 endpoint/field/signature contract is absent from the repository,
so the live v2 adapter is deliberately blocked rather than guessed. Adding it
later touches only this package.

---

## 4. Factory and configuration

`BillerAdapterFactory` is a registry keyed by `biller_code.strip().upper()`:

- `register(adapter)` adds or replaces an adapter.
- `get_adapter(biller_code)` returns it or raises `UnknownBillerError`.
- `is_registered` / `list_billers` support diagnostics.

`app/modules/biller_integration/registry.py` owns the production wiring:

- `BUILTIN_ADAPTER_SPECS` is a declarative tuple of
  `(biller_code, base_url_setting, builder, optional enabled_setting)`.
- `build_biller_adapter_factory(settings, extra_adapters=...)` instantiates the
  built-ins and appends injected adapters.
- Settings supply `electroco_base_url`, `aquaco_base_url`,
  `topupnet_base_url`, `testbiller_base_url` and `biller_timeout_seconds`.
- `app/modules/payments/router.py::get_biller_adapter_factory` is now a
  one-line delegate to this integration function.

Because the wiring lives in the integration package, onboarding a biller no
longer edits payment code.

---

## 5. Callback boundary (TopUpNet)

`app/modules/biller_integration/callbacks_router.py` exposes
`POST /api/v1/callbacks/topupnet`:

1. Verify the provider signature (fail-closed `401` while unconfigured).
2. `TopUpNetAdapter.parse_callback` normalizes the payload into
   `NormalizedCallbackEvent`; invalid payloads are `422`.
3. `SqlAlchemyCallbackDeduplicator.claim` inserts
   `(biller_code, event_id)` into `callback_events` under a unique constraint.
4. The first claim calls P2's `PaymentResultPort.apply_provider_result`; a
   duplicate is acknowledged `200`, audited as `CALLBACK_DUPLICATE_IGNORED`,
   and never touches the ledger again.

This is the P3/P2 seam: P3 owns transport, verification, normalization and
deduplication; P2 owns the payment state machine and wallet settlement.

---

## 6. Mock billers

`mocks/electroco`, `mocks/aquaco`, `mocks/topupnet` each provide:

- a FastAPI app with `/health`, `/_mock/config`, `/_mock/reset` and the provider
  endpoint, supporting latency and success/refused/fault/error scenarios;
- an in-process `*MockBiller` implementing `BillerPort` for unit/API tests
  without network sockets.

`tests/api/test_catalog_inquiry_e2e.py` drives the real catalog, fee and
adapters against these mocks. The ASGI-transport HC-3 test runs the real
`AquaCoAdapter` against the AquaCo mock app.

---

## 7. Tests that prove it

| Evidence | Location |
|---|---|
| Port/DTO/factory contract | `app/modules/biller_integration/tests/test_biller_contracts.py` |
| Per-adapter mapping (REST, SOAP, async, v2 helpers) | `adapters/*/tests/test_*_adapter.py`, `test_electroco_v2.py` |
| Mock server behaviour | `app/modules/biller_integration/tests/test_biller_mocks.py` |
| Callback verification + dedupe | `tests/api/test_topupnet_callback_e2e.py`, `tests/hard_cases/test_hc6.py` |
| HC-3 AquaCo refusal -> Failed/Refunded + clear SMS | `tests/hard_cases/test_hc3.py` |
| HC-8 new biller via factory/config | `tests/hard_cases/test_hc8.py` |

---

## 8. Adding a new biller (HC-8 extension guide)

The `TestBillerAdapter` is the worked example. To add `NEWCO`:

1. **Create the adapter package.**
   `app/modules/biller_integration/adapters/newco/__init__.py` and
   `adapter.py` with a class implementing `BillerPort`. Map every provider
   status to `COMPLETED` / `ACCEPTED` / `FAILED` / `UNKNOWN`; never invent a
   provider contract.
2. **Register the declarative spec.**
   Append to `BUILTIN_ADAPTER_SPECS` in
   `app/modules/biller_integration/registry.py`:
   ```python
   BillerAdapterSpec(
       biller_code="NEWCO",
       base_url_setting="newco_base_url",
       build=lambda base_url, timeout: NewCoAdapter(
           base_url=base_url, timeout_seconds=timeout
       ),
   )
   ```
   Use `enabled_setting="newco_base_url"` if the adapter is opt-in.
3. **Add configuration.**
   Add `newco_base_url: str | None = Field(default=None, alias="NEWCO_BASE_URL")`
   to `app/core/config.py` (a configuration file, permitted by NFR-4) and the
   value to `.env` / Compose.
4. **Catalog row + fee rule.** Add the biller and service through
   `POST /api/v1/admin/billers` + `/services`, or extend the idempotent seed.
   This is data, not code.
5. **Tests.** Add adapter contract tests under
   `adapters/newco/tests/` and an end-to-end case in `tests/hard_cases/`.

**Files touched:** only `biller_integration/`, `app/core/config.py`, env/Compose,
and tests. `payments/service.py`, `wallet/service.py` and `fees/service.py` are
unchanged �?" asserted mechanically by
`test_hc8_registry_discovers_new_biller_from_configuration_only`.

---

## 9. Limitations

- `NetCoAdapter` is an empty placeholder: the optional CSV batch contract is not
  in the repository.
- TopUpNet's HTTP signature header/algorithm/secret name is unspecified, so
  `UnconfiguredCallbackVerifier` rejects callbacks; a confirmed verifier must be
  supplied before production.
- ElectroCo v2 remains blocked pending the official contract.
- Mock servers are development/test fixtures, not production providers.
- No adapter implements retry loops; retry scheduling belongs to P2 and
  callback/notification retries to P4.
