# The key store of the operating system

PADOS keeps two kinds of secrets in the key store of the operating system. There is one module for it, one command for keys, and
one way to get a key back.

| What | Name of the entry | Bound to | Written by | Read by |
| --- | --- | --- | --- | --- |
| Key of a provider | `provider-key/ACME_API_KEY` | One address, for example `https://api.example.com` | A person: `pados provider-key set`, `rotate`, `delete` | `ProviderKeyResolver(address)`, inside one call |
| Password of the database of an installation | `database` | The installation | The installer | `InstallationSecrets(home)` |
| Control token of an installation | `control-token` | The installation | The installer | `InstallationSecrets(home)` |

- **Code.** `pados.enterprise.os_key_store` talks to the system. `pados.enterprise.key_store` says what is kept. A test refuses any
  other module that opens a key store.
- **One installation, one set of entries.** The scope is made from the path of `PADOS_HOME`. PADOS started from its source has its
  own scope, `checkout`. When a folder is moved, its keys have to be typed again.
- **Order.** An environment variable with the name of the key is used first; it is not bound to an address. Then the saved key.
- **Not reachable for providers.** `database` and `control-token` are no names a provider may use. A gateway contract that names
  `secretref://os/...` is refused (`GATEWAY_AUTH_REFERENCE_RESERVED`), and the resolver reads only entries of providers.
- **Sign-in with Microsoft or Google.** The client secret (`PADOS_OIDC_...`) can be saved the same way, for the address of the
  issuer, for example `--for https://login.microsoftonline.com` or `--for https://accounts.google.com`. PADOS sends it to the token
  address which that issuer names.
- **Credentials of compute nodes** are not in this store. They stay in files that only the owner can read, inside the folder of
  the node registry, or in an environment variable.

## By system

| System | Store | Without it |
| --- | --- | --- |
| Windows | Credential Manager of the account that runs PADOS. The entries stay on this computer | `KEY_STORE_NOT_AVAILABLE` |
| Linux with a desktop session | Secret Service, through `secret-tool` (package `libsecret-tools`) | `KEY_STORE_NO_SECRET_SERVICE` |
| Linux server without a desktop session | None | `KEY_STORE_NO_SECRET_SERVICE`. Use environment variables of the service |
| Others | None | `KEY_STORE_NOT_ON_THIS_SYSTEM` |

A refusal is the end: PADOS never writes a secret into a file instead. On Linux it keeps a list of names, addresses and times in
`config/key-names.json` in the folder of PADOS (from the source: `runtime/local/key-names.json`), because `secret-tool` can not list entries without showing values. This list holds no
key, and a changed list gives no key to another address, because the entry itself holds the address.

## What it protects against, and what not

| Way to a key | Answer |
| --- | --- |
| Command line and history | A key is typed without being shown. No command takes one as an argument |
| Log, error, page, backup, export | Errors are fixed words. `SecretValue` does not print. No file holds a key, so no backup does. The list of names on Linux holds none |
| Environment of an agent or another child | Nothing is put into the environment. `secret-tool` gets a value through a pipe and starts with a short list of variables |
| Another provider that names the same key | Refused unless scheme, host and port are those the key was saved for |
| A provider that names a secret of PADOS | Refused by name when it is saved, and by kind when it is read |
| Another installation of the same account | Has other entries |
| **Another program of the same account** | **Not protected.** It can read the key store, as it can read environment variables |
| A key in the memory of the PADOS process | Not protected. The bytes given to Windows are cleared after saving; Python keeps copies until it frees them |

## For the Windows setup

The branch of the installer has a store of its own. When it is merged, this module takes its place. The entry names and the scope are
the same (`PADOS/<16 characters>/database`), so the database password and the control token of an existing test installation stay readable.

| In the installer | Becomes |
| --- | --- |
| `pados.install.credentials` and `credentials_windows`: `store_for(home)` | Removed. `InstallationSecrets(home)` with `get`, `set`, `remove`, `kind` |
| `credentials.DATABASE`, `CONTROL_TOKEN`, `home_id`, `CredentialError` | `key_store.DATABASE`, `CONTROL_TOKEN`, `scope_of`, `KeyStoreError` (also has `code`). `CredentialError` was a `RuntimeError`, `KeyStoreError` is a `ValueError`: check each `except` |
| `credentials.installed_home()` | `pados.install.home.installed_home()`. It asks only for `PADOS_CONFIG_FILE` |
| `credentials.new_secret()` | Moves to the caller (`secrets.token_urlsafe`) |
| `file_store`, `FileStore` (`PROTECTED_FILE`) | Removed. On a system without a store the installer keeps using what the owner sets: `PADOS_DB_PASSWORD` in the environment, and `config/control.token`, and says so |
| `desktop_data.delete`: loop over `store.names()` | `key_store.delete_everything(home)`: every entry of this installation, its provider keys too, and nothing else. On a system without a store it refuses with `KEY_STORE_NO_SECRET_SERVICE` or `KEY_STORE_NOT_ON_THIS_SYSTEM`: then there is nothing to delete |
| `local_postgres`, `postgres_cli`, `envfile`, `control_token`: parameter `CredentialStore` | `InstallationSecrets` |
| `secretref://os/database` in `pados.env` (`envfile.OS_STORE_REF`) | Stays. Only `envfile` reads it |
| `enterprise/secrets.py`: `_stored_value`, `_ServiceEnvironment`, `service_environment`, `environment_secret_present`, the fallback in `EnvironmentSecretResolver` | Removed. Calls use `ProviderKeyResolver(address)` and `key_present(name, address)` |
| `identity/oidc/flow.py`, `external_integrations/routes.py`, `providers/diagnostics.py`: `service_environment()` | The version of this branch |
| `identity/cli.py`: `_stored_control_value` | Stays, through `InstallationSecrets` |
| `pados secret set/list/remove NAME` for keys of providers | Removed: `pados provider-key set/rotate/list/delete` |
| `pados secret set NAME --stdin` | Removed for keys of providers: a person types the key |
| `pados secret rotate database`, `rotate control-token`, `show-control-token`, `set database` (own PostgreSQL server) | Stay in the installer, with `InstallationSecrets`: a new database password must change in the server and in the store together |
| Entries `env/NAME` that a test installation saved | Not read. They have no address. `delete_everything` removes them; type the key again |
| `shutil.which("secret-tool")` | Must not come back: a program is found with `find_program` |
| The acceptance run of the installer package, `tests/install/*`, `docs/install/WINDOWS_INSTALLER*.md`, `INSTALLATION_ARCHITECTURE.md` | The new names and commands |

`InstallationSecrets` asks no question, opens no window on Windows, needs no console, no configuration file and no database, and takes the
folder as an argument. Values may have up to 2,560 bytes. On a Linux desktop the system itself may ask to open a locked store.
