import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
with (BASE_DIR / "config" / "settings.json").open(
    "r", encoding="utf-8"
) as settings_file:
    CONFIG = json.load(settings_file)

LLM_CONFIG = CONFIG["llm"]
BASE_URL = LLM_CONFIG["base_url"].rstrip("/")
TEMPERATURE = LLM_CONFIG.get("temperature", 0.2)
REQUEST_TIMEOUT = LLM_CONFIG.get("timeout_seconds", 300)
PUBLIC_API_TIMEOUT = 20
MAX_TOOL_ROUNDS = 5

with (BASE_DIR / "agents" / "country-agent.md").open(
    "r", encoding="utf-8"
) as instructions_file:
    AGENT_INSTRUCTIONS = instructions_file.read()

COUNTRY_TOOL = {
    "type": "function",
    "function": {
        "name": "get_country_info",
        "description": (
            "Look up a country's region and two-letter ISO code using the "
            "public FIRST country data API."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "country": {
                    "type": "string",
                    "description": "Country name, for example Japan or Brazil",
                }
            },
            "required": ["country"],
            "additionalProperties": False,
        },
    },
}


def get_json(url: str, timeout: int) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "LocalAgentsDemo/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def lm_studio_request(endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{BASE_URL}{endpoint}"
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        method="GET" if body is None else "POST",
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError("LM Studio returned an unexpected JSON response.")
    return result


def get_model() -> str:
    configured_model = LLM_CONFIG.get("model", "auto")
    if configured_model != "auto":
        return configured_model

    result = lm_studio_request("/models")
    models = result.get("data")
    if not isinstance(models, list) or not models:
        raise RuntimeError("No models are available in LM Studio.")
    model_id = models[0].get("id") if isinstance(models[0], dict) else None
    if not isinstance(model_id, str) or not model_id:
        raise RuntimeError("LM Studio did not return a valid model ID.")
    return model_id


def get_country_info(country: str) -> dict[str, Any]:
    country = country.strip()
    if not country:
        raise ValueError("A country name is required.")
    if len(country) > 100:
        raise ValueError("The country name must be 100 characters or fewer.")

    url = "https://api.first.org/data/v1/countries?limit=300"
    result = get_json(url, PUBLIC_API_TIMEOUT)
    if not isinstance(result, dict):
        raise RuntimeError("The country API returned unexpected data.")
    countries = result.get("data")
    if not isinstance(countries, dict):
        raise RuntimeError("The country API did not return a country list.")

    match = next(
        (
            (code, entry)
            for code, entry in countries.items()
            if isinstance(code, str)
            and isinstance(entry, dict)
            and isinstance(entry.get("country"), str)
            and entry["country"].casefold() == country.casefold()
        ),
        None,
    )
    if match is None:
        return {
            "found": False,
            "country": country,
            "message": "No matching country was found.",
        }
    code, data = match

    return {
        "found": True,
        "country": data.get("country"),
        "iso2": code,
        "region": data.get("region"),
        "source": "FIRST country data API",
    }


def execute_tool(name: str, arguments_json: str) -> dict[str, Any]:
    if name != "get_country_info":
        return {"error": f"Unknown tool: {name}"}
    try:
        arguments = json.loads(arguments_json)
    except json.JSONDecodeError as error:
        return {"error": f"Tool arguments were not valid JSON: {error}"}
    if not isinstance(arguments, dict):
        return {"error": "Tool arguments must be a JSON object."}

    country = arguments.get("country")
    if not isinstance(country, str) or not country.strip():
        return {"error": "The country argument must be a non-empty string."}
    try:
        return get_country_info(country)
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        RuntimeError,
        ValueError,
    ) as error:
        return {"error": f"Could not look up country: {error}"}


def handle_user_message(
    messages: list[dict[str, Any]], user_text: str, model: str
) -> str:
    history_length = len(messages)
    try:
        return _handle_user_message(messages, user_text, model)
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        RuntimeError,
    ):
        del messages[history_length:]
        raise


def _handle_user_message(
    messages: list[dict[str, Any]], user_text: str, model: str
) -> str:
    messages.append({"role": "user", "content": user_text})

    for _ in range(MAX_TOOL_ROUNDS):
        result = lm_studio_request(
            "/chat/completions",
            {
                "model": model,
                "messages": messages,
                "temperature": TEMPERATURE,
                "tools": [COUNTRY_TOOL],
                "tool_choice": "auto",
            },
        )
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("LM Studio returned no chat completion choices.")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise RuntimeError("LM Studio returned an invalid chat completion choice.")
        assistant_message = choice.get("message")
        if not isinstance(assistant_message, dict):
            raise RuntimeError("LM Studio returned an invalid assistant message.")

        tool_calls = assistant_message.get("tool_calls") or []
        if not isinstance(tool_calls, list):
            raise RuntimeError("LM Studio returned invalid tool calls.")
        if not tool_calls:
            answer = assistant_message.get("content")
            answer = answer if isinstance(answer, str) else ""
            messages.append({"role": "assistant", "content": answer})
            return answer

        messages.append(assistant_message)
        for tool_call in tool_calls:
            if not isinstance(tool_call, dict):
                raise RuntimeError("LM Studio returned a malformed tool call.")
            function = tool_call.get("function")
            if not isinstance(function, dict):
                raise RuntimeError("LM Studio returned a malformed tool function.")
            call_id = tool_call.get("id")
            name = function.get("name")
            arguments_json = function.get("arguments")
            if not isinstance(call_id, str) or not isinstance(name, str):
                raise RuntimeError("LM Studio returned an incomplete tool call.")
            if not isinstance(arguments_json, str):
                raise RuntimeError("LM Studio returned invalid tool arguments.")

            tool_result = execute_tool(name, arguments_json)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": json.dumps(tool_result, ensure_ascii=False),
                }
            )

    raise RuntimeError("The model exceeded the maximum number of tool-call rounds.")


def main() -> int:
    try:
        model = get_model()
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        RuntimeError,
    ) as error:
        print(f"Could not connect to LM Studio: {error}")
        print("Check that LM Studio is running and its local server is started.")
        return 1

    print(f"Country Information Agent ({model})")
    print("Ask about a country's facts, or type 'exit' to quit.\n")
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": AGENT_INSTRUCTIONS}
    ]

    while True:
        try:
            user_text = input("You: ").strip()
        except EOFError:
            print()
            return 0
        if user_text.lower() in {"exit", "quit"}:
            return 0
        if not user_text:
            continue

        try:
            answer = handle_user_message(messages, user_text, model)
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            RuntimeError,
        ) as error:
            print(f"\nError: {error}\n")
            continue
        print(f"\nAgent: {answer}\n")


if __name__ == "__main__":
    raise SystemExit(main())
