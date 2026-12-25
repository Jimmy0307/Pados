# The key store of the operating system

PADOS keeps two kinds of secrets in the key store of the operating system. There is one module for it, one command for keys, and
one way to get a key back.

| What | Name of the entry | Bound to | Written by | Read by |
| --- | --- | --- | --- | --- |
| Key of a provider | `provider-key/ACME_API_KEY` | One address, for example `https://api.example.com`, or one whole issuer | A person: `pados provider-key set`, `rotate`, `delete` | `ProviderKeyResolver(address)`, inside one call |
| Password of the database of an installation | `database` | The installation | The installer | `InstallationSecrets(home)` |
| Control token of an installation | `control-token` | The installation | The installer | `InstallationSecrets(home)` |

- **Code.** `pados.enterprise.os_key_store` talks to the system. `pados.enterprise.key_store` says what is kept. A test refuses any
  other module that opens a key store.
- **One installation, one set of entries.** The scope is made from the real path of `PADOS_HOME`, so a junction, a short name or
  a drive letter of `subst` finds the same keys. PADOS started from its source has its
  own scope, `checkout`. When a folder is moved, its keys have to be typed again.
- **Order.** An environment variable with the name of the key is used first; it is not bound to an address. Then the saved key.
- **Not reachable for providers.** `database` and `control-token` are no names a provider may use. A gateway contract that names
  `secretref://os/...` is refused (`GATEWAY_AUTH_REFERENCE_RESERVED`), and the resolver reads only entries of providers.
- **Sign-in services.** The client secret (`PADOS_OIDC_...`) is saved with `--issuer` in place of `--for`, and is bound to the whole
  issuer with its path: `--issuer https://accounts.google.com`, `--issuer https://login.microsoftonline.com/<tenant GUID>/v2.0` (for
  several tenants, `{tenantid}` in place of the GUID), or the `issuer` of the configuration, exactly as it is written there. Two services on one
  host do not share a secret, and a model on that host does not get it. PADOS sends it to the token address which that issuer names.
- **Deleting an installation** clears its whole scope. It needs no readable list of names on Linux, and it also clears the
  scope of the folder as it is written, where test installations made before 24 December 2026 have their entries. It has to run while the
  folder is still there. Entries that such an installation saved under a spelling nobody names any more are not found; on Windows they
  are visible as `PADOS/...` in the Credential Manager.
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
| Another sign-in service, or a model, on the same host | Does not get the secret of a sign-in service: the whole issuer must be equal |
| Another installation of the same account | Has other entries |
| **Another program of the same account** | **Not protected.** It can read the key store, as it can read environment variables |
| A key in the memory of the PADOS process | Not protected. The bytes given to Windows are cleared after saving; Python keeps copies until it frees them |

## In an installation

- The setup and `pados init --managed-database` save the password of the private database and the control token here. The configuration
  names the password as `secretref://os/database`; only `envfile` reads that reference.
- `pados secret rotate database` changes the password in the server and here together. `pados secret rotate control-token` makes a new
  token. `pados secret show-control-token` shows it at a terminal. `pados secret set database` is for a PostgreSQL server of your own.
- If the token that PADOS has does not fit the hash in the configuration, a rotation was killed, and the next start makes a new token. So a
  hash that you write into `pados.env` yourself is replaced. For a token of your own, set `PADOS_CONTROL_API_TOKEN_HASH` in the environment.
- On a system without a key store, the control token stays in `config/control.token`, which only the owner can read, and the password
  comes from the environment (`PADOS_DB_PASSWORD`). A key store that only fails is an error, not such a system.
- The uninstaller clears the whole scope when you choose to delete the data, the keys of providers too. When the data stays, all entries
  stay. When the data could be deleted only in part, or its folder could not be reached or found, it deletes no more and says that keys
  may still be there: a folder that is missing may have been moved. A folder that is there and empty loses its entries, unless another
  installation uses it.
- `InstallationSecrets` asks no question, opens no window on Windows, needs no console, no configuration file and no database, and takes
  the folder as an argument. Values may have up to 2,560 bytes. On a Linux desktop the system itself may ask to open a locked store.
