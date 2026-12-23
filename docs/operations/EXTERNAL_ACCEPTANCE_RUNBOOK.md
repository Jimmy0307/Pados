# External services: set up, then test for real

PADOS can use seven services that are not part of it. In this version **none of them was tested with the real service**.
This page says what was tested instead, and how you test the real one.

## The seven and their labels

| Service | Label | What the label rests on | Set it up |
|---|---|---|---|
| Microsoft Entra ID sign-in | `SIMULATED_PASS`, `NOT_LIVE_VALIDATED` | Whole sign-in against a fake issuer: `tests/identity/oidc/test_oidc_flow.py` | [OIDC_SETUP.md](../identity/OIDC_SETUP.md) |
| Google sign-in | `SIMULATED_PASS`, `NOT_LIVE_VALIDATED` | The same tests with the Google preset | [OIDC_SETUP.md](../identity/OIDC_SETUP.md) |
| Company AI gateway | `SIMULATED_PASS`, `NOT_LIVE_VALIDATED` | Simulated gateway: `scripts/dogfood/gateway_simulated_e2e.py` | [ENTERPRISE_GATEWAY_LIVE_ACCEPTANCE.md](../local-compute/ENTERPRISE_GATEWAY_LIVE_ACCEPTANCE.md) |
| Approval with a WebAuthn device | `SIMULATED_PASS`, `NOT_LIVE_VALIDATED` | Software device: `tests/integration/test_final_convergence_product_loop_postgres.py` | [REMOTE_OPERATIONS_V1.md](../remote/REMOTE_OPERATIONS_V1.md) |
| ClamAV virus scanner | `ADAPTER_READY`, `NOT_LIVE_VALIDATED` | The program is replaced by a function: `tests/remote/test_malware_scanner.py` | [FILE_STAGING_AND_BULK_TRANSFER.md](../remote/FILE_STAGING_AND_BULK_TRANSFER.md) |
| Search in your own documents | `SIMULATED_PASS`, `NOT_LIVE_VALIDATED` | Measured on public documents of this repository, not on private ones: `scripts/benchmarks/knowledge_retrieval_benchmark.py` | [KNOWLEDGE_BASE.md](../product/KNOWLEDGE_BASE.md) |
| Paid model API (OpenAI format) | `SIMULATED_PASS`, `NOT_LIVE_VALIDATED` | Small stand-in server on this computer: `tests/external_integrations/test_acceptance_services.py` | [ENTERPRISE_GATEWAY_ADAPTER.md](../local-compute/ENTERPRISE_GATEWAY_ADAPTER.md) |

What the labels mean:

- `ADAPTER_READY`: the code and its refusals are tested. The service was replaced by something very simple.
- `SIMULATED_PASS`: the whole flow passed, but with a stand-in for the service.
- `NOT_LIVE_VALIDATED`: nobody has tested it with the real service.

A label belongs to a version of PADOS. Your own test does not change it. Keep your evidence file as the proof.

## Set up

Open **Control Center → Settings → External integrations**. For each service the page shows what is missing or refused
and gives the text of the configuration to copy.

- The page does not write these files. The operator writes them on the PADOS computer. This is on purpose: a browser must
  not be able to change who may sign in, who may approve or which program runs.
- A gateway and a model API are the exception: add them on **AI models & connections**.
- Put a key only into the environment variable that the page names. Never put it into a file.
- Restart PADOS after a change.

A public model API (an `https` address on the internet) also needs a gateway contract. Use the template of the page. It
starts with `"execution_enabled": false`; the test needs `true`, because it asks the model one question.

## Test the real service

Run the script on the PADOS computer, with the same settings and environment variables as PADOS. For an installed PADOS
add `--home` and its folder. PADOS must be running, except for `clamav` and `corpus`. Options such as `--home`, `--out`
and `--wait-seconds` come before the name of the test.

| Test | Command after `python scripts/acceptance/external_acceptance.py` | What you do |
|---|---|---|
| Sign-in | `oidc --provider entra` (the `id` in your file) | Sign in when the script asks |
| Gateway | `gateway --provider ID --model MODEL` | Nothing. PADOS sends one fixed public sentence |
| Model API | `api-provider --provider ID --model MODEL` | Nothing. The vendor may charge for one short answer |
| ClamAV | `clamav` | Nothing |
| Device | `webauthn --authenticator physical --device-make MAKE --device-model MODEL` | Accept one waiting result and confirm it with the device |
| Documents | `corpus --folder DIR --questions FILE --database-url URL` | Write the questions first, see below |

Each run writes one JSON file into `runtime/local/external-acceptance` (Git ignores it).

| Result | Exit code | Meaning |
|---|---|---|
| `LIVE_PASS` | 0 | Every check passed and no stand-in was found |
| `FAIL` | 1 | A check failed. Its code is in the file |
| `NOT_CONFIGURED` | 3 | Something is missing. The file names it |
| `SIMULATED_PASS` | 4 | Every check passed, but with a stand-in. This is not a live result |

The script never gives `LIVE_PASS` for an address of this computer or for a name reserved for tests (such as
`example.com`). So a real gateway behind a tunnel on `127.0.0.1` also ends as `SIMULATED_PASS`: use its real address.

## What a live result does not say

- **Sign-in:** one person signed in and one forged attempt was refused. Other people and rules were not tested.
- **Gateway and model API:** PADOS cannot see who runs the server behind the address.
- **ClamAV:** the standard test text was found. The version is what the program says about itself.
- **Device:** PADOS does not check attestation, so it cannot tell a physical device from a software one. The make, the
  model and the word "physical" are stated by you, and the file says so.
- **Documents:** the numbers are true only for your documents and your questions.

## Your own documents

The test runs on this computer only. It needs the local search model and an empty, migrated database whose name starts
with `pados_bench_`; [KNOWLEDGE_BASE.md](../product/KNOWLEDGE_BASE.md) explains both. The questions file needs at least
ten different questions. File names are relative to the folder:

```json
{"questions": [{"question": "Which form do I need for a new supplier?", "expected": ["purchasing/suppliers.md"]}],
 "unanswerable": ["How do I bake bread?"]}
```

The test passes when the expected document is in the first five for 80 percent of the questions
(`--min-success-at-5` can raise this, not lower it, and the file records it). **Delete the database afterwards: it holds the text of your
documents.** The evidence file holds only numbers.
