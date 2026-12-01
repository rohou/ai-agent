import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = BASE_DIR / "config" / "settings.json"

with SETTINGS_PATH.open("r", encoding="utf-8") as settings_file:
    CONFIG = json.load(settings_file)

LLM_CONFIG = CONFIG["llm"]
AGENT_CONFIG = CONFIG["agent"]
BASE_URL = LLM_CONFIG["base_url"].rstrip("/")
TEMPERATURE = LLM_CONFIG.get("temperature", 0.2)
REQUEST_TIMEOUT = LLM_CONFIG.get("timeout_seconds", 300)
MAX_TOOL_ROUNDS = 5
PUBLIC_API_TIMEOUT = 20

with (BASE_DIR / AGENT_CONFIG["instructions"]).open(
    "r", encoding="utf-8"
) as instructions_file:
    AGENT_INSTRUCTIONS = instructions_file.read()

WEATHER_TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": (
            "Get the current weather for a city using Open-Meteo. "
            "Use this for requests about current weather."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "city": {
                    "type": "string",
                    "description": "City name, for example Paris or Tokyo",
                }
            },
            "required": ["city"],
            "additionalProperties": False,
        },
    },
}

WEATHER_CODES = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def get_json(url: str, timeout: int) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError("The API returned an unexpected JSON response.")
    return result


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


def get_weather(city: str) -> dict[str, Any]:
    city = city.strip()
    if not city:
        raise ValueError("A city name is required.")
    if len(city) > 100:
        raise ValueError("The city name must be 100 characters or fewer.")

    geocoding_query = urllib.parse.urlencode(
        {"name": city, "count": 1, "language": "en", "format": "json"}
    )
    geocoding_url = (
        "https://geocoding-api.open-meteo.com/v1/search?" + geocoding_query
    )
    geocoding_result = get_json(geocoding_url, PUBLIC_API_TIMEOUT)
    locations = geocoding_result.get("results", [])
    if not isinstance(locations, list):
        raise RuntimeError("Open-Meteo returned unexpected geocoding data.")
    if not locations:
        return {"found": False, "city": city, "message": "No matching city was found."}

    location = locations[0]
    if not isinstance(location, dict):
        raise RuntimeError("Open-Meteo returned unexpected location data.")
    latitude = location.get("latitude")
    longitude = location.get("longitude")
    if not isinstance(latitude, (int, float)) or not isinstance(
        longitude, (int, float)
    ):
        raise RuntimeError("Open-Meteo did not return valid coordinates.")

    forecast_query = urllib.parse.urlencode(
        {
            "latitude": latitude,
            "longitude": longitude,
            "current": (
                "temperature_2m,relative_humidity_2m,apparent_temperature,"
                "precipitation,weather_code,wind_speed_10m"
            ),
            "timezone": "auto",
        }
    )
    forecast_url = (
        "https://api.open-meteo.com/v1/forecast?" + forecast_query
    )
    forecast = get_json(forecast_url, PUBLIC_API_TIMEOUT)
    current = forecast.get("current")
    units = forecast.get("current_units", {})
    if not isinstance(current, dict) or not isinstance(units, dict):
        raise RuntimeError("Open-Meteo returned unexpected current weather data.")

    weather_code = current.get("weather_code")
    condition = (
        WEATHER_CODES.get(weather_code, f"WMO weather code {weather_code}")
        if isinstance(weather_code, int)
        else "Unknown conditions"
    )
    return {
        "found": True,
        "location": {
            "name": location.get("name"),
            "admin1": location.get("admin1"),
            "country": location.get("country"),
            "timezone": location.get("timezone"),
        },
        "current": {
            "observed_at": current.get("time"),
            "condition": condition,
            "temperature": {
                "value": current.get("temperature_2m"),
                "unit": units.get("temperature_2m"),
            },
            "feels_like": {
                "value": current.get("apparent_temperature"),
                "unit": units.get("apparent_temperature"),
            },
            "relative_humidity": {
                "value": current.get("relative_humidity_2m"),
                "unit": units.get("relative_humidity_2m"),
            },
            "precipitation": {
                "value": current.get("precipitation"),
                "unit": units.get("precipitation"),
            },
            "wind_speed": {
                "value": current.get("wind_speed_10m"),
                "unit": units.get("wind_speed_10m"),
            },
        },
    }


def execute_tool(name: str, arguments_json: str) -> dict[str, Any]:
    if name != "get_weather":
        return {"error": f"Unknown tool: {name}"}
    try:
        arguments = json.loads(arguments_json)
    except json.JSONDecodeError as error:
        return {"error": f"Tool arguments were not valid JSON: {error}"}
    if not isinstance(arguments, dict):
        return {"error": "Tool arguments must be a JSON object."}

    city = arguments.get("city")
    if not isinstance(city, str) or not city.strip():
        return {"error": "The city argument must be a non-empty string."}
    try:
        return get_weather(city)
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        RuntimeError,
        ValueError,
    ) as error:
        return {"error": f"Could not retrieve weather: {error}"}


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
                "tools": [WEATHER_TOOL],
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
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as error:
        print(f"Could not connect to LM Studio: {error}")
        print("Check that LM Studio is running and its local server is started.")
        return 1

    print(f"{AGENT_CONFIG.get('name', 'Local Weather Agent')} ({model})")
    print("Ask about current weather, or type 'exit' to quit.\n")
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
