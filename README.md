# Local Agents: Weather, Currency, Country, and SAP FSM

Four small Python chat agents use a local model served by LM Studio. The
weather agent can request `get_weather`, which retrieves current conditions
from Open-Meteo. The currency agent can request `convert_currency`, which uses
Frankfurter's latest available exchange rates. The country agent can request
`get_country_info` from the public FIRST country data API to look up a country's
region and two-letter ISO code. The SAP FSM agent can retrieve a service call
and its sub-resources using the read-only `get_service_call` operation. The
public APIs require no key; the SAP FSM agent requires OAuth credentials and
tenant headers. No Python packages are required.

## Run it

1. In LM Studio, load a model that supports tool/function calling and start the
   local server. The default address in `config/settings.json` is
   `http://localhost:1234/v1`.
2. Activate your Python environment in the VS Code terminal.
3. From this folder, choose which agent to run:

   ```powershell
   python main.py
   ```

   starts the weather agent, while:

   ```powershell
   python currency_agent.py
   ```

   starts the currency agent, and:

   ```powershell
   python country_agent.py
   ```

   starts the country information agent, and:

   ```powershell
   python sap_fsm_agent.py
   ```

   starts the SAP FSM service-call agent. Ask `What's the current weather in
   Tokyo?`, `Convert 100 USD to EUR`, `Which region is Japan in?`, or
   `Retrieve service call code=123`, respectively. Type `exit` to quit.

### SAP FSM credentials

The SAP agent is read-only and uses only the GET composite-tree service-call
endpoint from the supplied OpenAPI file. A missing service call or empty API
response is reported as “No data found.” You can keep its configuration in a
local JSON file:

```powershell
Copy-Item config\sap_fsm.example.json config\sap_fsm.local.json
code config\sap_fsm.local.json
```

Replace the example values in `config/sap_fsm.local.json` with the OAuth client
ID and secret, account and company IDs, and client app ID/version from your FSM
setup. Set `cluster` to your FSM cluster. Set `api_base_url` if your tenant or
API gateway uses a different base URL; an empty value uses `https://` followed
by the configured cluster (for example, `https://de.fsm.cloud.sap`). The
`cluster` value can be either `de.fsm.cloud.sap` or `https://de.fsm.cloud.sap`;
do not include an API path in it.

The local config is ignored by Git. It contains plaintext credentials, so keep
it on a trusted machine and never commit or share it. Environment variables
with names such as `SAP_FSM_CLIENT_ID` take precedence over values in the file
if you prefer to use them.

Set `llm.model` in `config/settings.json` to a model ID from LM Studio if you
don't want the app to select the first model automatically.

## Tests

Run the unit tests with:

```powershell
python -m unittest discover -s tests -v
```

The tests mock public API and LM Studio responses, so they do not require a
running local server or an internet connection.
