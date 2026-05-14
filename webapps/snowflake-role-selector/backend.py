import ast
import copy
import json
import logging
import re
import traceback
from urllib.parse import urlparse

import dataiku
from flask import jsonify, request


AVAILABLE_ROLES_QUERY = "SELECT CURRENT_AVAILABLE_ROLES();"
DEFAULT_ROLE_VARIABLE_NAME = "SNOWFLAKE_ROLE"
ROLE_VARIABLE_PATTERN = re.compile(r"^\$\{([^}]+)\}$")
logger = logging.getLogger(__name__)


def _error(message, status_code=400):
    response = jsonify({"error": message})
    response.status_code = status_code
    return response


def _server_error(message, exc):
    logger.error("%s: %s\n%s", message, exc, traceback.format_exc())
    return _error("%s: %s" % (message, exc), 500)


def _browser_auth_info():
    headers = dict(request.headers)
    try:
        return dataiku.api_client().get_auth_info_from_browser_headers(headers)
    except Exception as exc:
        logger.warning("Unable to resolve browser auth info: %s", exc)
        return {}


def _get_user_properties(client):
    settings = client.get_own_user().get_settings()
    return settings, settings.user_properties


def _safe_attr(obj, attr_name):
    try:
        return getattr(obj, attr_name)
    except Exception:
        return None


def _connection_name(connection):
    if isinstance(connection, str):
        return connection
    if isinstance(connection, dict):
        return connection.get("name") or connection.get("id")
    return _safe_attr(connection, "name") or _safe_attr(connection, "id")


def _connection_type(connection):
    if isinstance(connection, dict):
        return connection.get("type")
    return _safe_attr(connection, "type")


def _connection_handle_type(client, connection_name):
    connection = client.get_connection(connection_name)
    try:
        return connection.get_type()
    except Exception:
        pass

    try:
        return connection.get_settings().get_raw().get("type")
    except Exception:
        pass

    try:
        info = connection.get_info()
        if isinstance(info, dict):
            return info.get("type")
        return _safe_attr(info, "type")
    except Exception:
        return None


def _connection_list_items(client):
    connections = client.list_connections()
    if isinstance(connections, dict) and isinstance(connections.get("connections"), dict):
        connections = connections["connections"]
    if isinstance(connections, dict) and isinstance(connections.get("connections"), list):
        connections = connections["connections"]

    if isinstance(connections, dict):
        return [(name, connection) for name, connection in connections.items()]
    return [(None, connection) for connection in connections]


def _connection_params(client, connection_name):
    connection = client.get_connection(connection_name)

    try:
        info = connection.get_info()
        params = info.get_params()
        if params is not None:
            return params
    except Exception:
        pass

    settings = connection.get_settings()
    return settings.get_raw().get("params", {})


def _role_variable_name(params):
    role_value = str(params.get("role", "")).strip()
    match = ROLE_VARIABLE_PATTERN.match(role_value)
    if match:
        variable_reference = match.group(1).strip()
        if variable_reference.startswith("userProperty:"):
            return variable_reference.split(":", 1)[1].strip()
        return variable_reference
    return DEFAULT_ROLE_VARIABLE_NAME


def _role_is_parameterized(params):
    return ROLE_VARIABLE_PATTERN.match(str(params.get("role", "")).strip()) is not None


def _list_snowflake_connections(client):
    snowflake_connections = []
    for listed_name, connection in _connection_list_items(client):
        connection_name = listed_name or _connection_name(connection)
        if not connection_name:
            logger.warning("Skipping connection with no usable name: %r", connection)
            continue

        connection_type = _connection_type(connection)
        if connection_name and not connection_type:
            connection_type = _connection_handle_type(client, connection_name)

        connection_type = str(connection_type or "")
        if connection_name and "snowflake" in connection_type.lower():
            params = {}
            try:
                params = _connection_params(client, connection_name)
            except Exception:
                pass

            variable_name = _role_variable_name(params)
            snowflake_connections.append({
                "name": connection_name,
                "label": "%s (%s)" % (connection_name, connection_type),
                "roleVariableName": variable_name,
                "roleIsParameterized": _role_is_parameterized(params)
            })

    return sorted(snowflake_connections, key=lambda item: item["name"].lower())


def _connection_exists(client, connection_name):
    return "snowflake" in str(_connection_handle_type(client, connection_name) or "").lower()


def _coerce_roles(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]

    raw_value = str(value).strip()
    if not raw_value:
        return []

    try:
        parsed_value = json.loads(raw_value)
        if isinstance(parsed_value, list):
            return [str(item).strip() for item in parsed_value if str(item).strip()]
    except Exception:
        pass

    try:
        parsed_value = ast.literal_eval(raw_value)
        if isinstance(parsed_value, (list, tuple, set)):
            return [str(item).strip() for item in parsed_value if str(item).strip()]
    except Exception:
        pass

    trimmed_value = raw_value.strip("[]")
    return [part.strip().strip("'\"") for part in re.split(r"\s*,\s*", trimmed_value) if part.strip()]


def _snowflake_account_from_host(host):
    raw_host = str(host or "").strip()
    if not raw_host:
        raise ValueError("Snowflake connection is missing a host")

    parsed = urlparse(raw_host if "://" in raw_host else "//%s" % raw_host)
    hostname = (parsed.hostname or raw_host).strip().strip("/")
    if hostname.endswith(".snowflakecomputing.com"):
        return hostname[: -len(".snowflakecomputing.com")]
    return hostname


def _snowflake_host(params):
    raw_host = str(params.get("host") or params.get("url") or "").strip()
    if not raw_host:
        raise ValueError("Snowflake connection is missing a host")

    parsed = urlparse(raw_host if "://" in raw_host else "//%s" % raw_host)
    return (parsed.hostname or raw_host).strip().strip("/")


def _non_parameterized_value(value):
    value = str(value or "").strip()
    if value and not ROLE_VARIABLE_PATTERN.match(value) and not value.startswith("e:AES:"):
        return value
    return None


def _credential_value(credential, *names):
    if not credential:
        return None
    for name in names:
        if isinstance(credential, dict):
            value = credential.get(name)
        else:
            value = _safe_attr(credential, name)
        if value:
            return value
    return None


def _ensure_user_property(client, variable_name, default_value=""):
    if not variable_name:
        return

    settings, user_properties = _get_user_properties(client)
    if variable_name not in user_properties:
        user_properties[variable_name] = default_value
        settings.save()


def _set_only_role_user_property(client, role_variable_name, role_name):
    settings, user_properties = _get_user_properties(client)
    user_properties[role_variable_name] = role_name
    settings.save()


def _snowflake_connect_kwargs(params, oauth_access_token):
    hostname = _snowflake_host(params)
    connect_kwargs = {
        "host": hostname,
        "account": _snowflake_account_from_host(hostname),
        "authenticator": "oauth",
        "token": oauth_access_token
    }

    optional_params = {
        "warehouse": params.get("warehouse"),
        "database": params.get("db") or params.get("database"),
        "schema": params.get("defaultSchema") or params.get("schema")
    }

    for name, value in optional_params.items():
        value = _non_parameterized_value(value)
        if value:
            connect_kwargs[name] = value

    return connect_kwargs


def _get_oauth_access_token(client, connection_name, role_variable_name=None):
    _ensure_user_property(client, role_variable_name)
    connection = client.get_connection(connection_name)
    try:
        credential = connection.get_info().get_oauth2_credential()
    except Exception as exc:
        if "Unknown DSS variable" not in str(exc):
            raise
        logger.warning(
            "Connection info resolution failed for %s because the role variable is unknown. "
            "Temporarily blanking the connection role to retrieve the OAuth credential.",
            connection_name
        )
        credential = _get_oauth2_credential_with_blank_role(connection)
    return _credential_value(credential, "accessToken", "access_token", "token", "oauthAccessToken")


def _get_oauth2_credential_with_blank_role(connection):
    settings = connection.get_settings()
    raw_settings = settings.get_raw()
    original_params = copy.deepcopy(raw_settings.get("params", {}))
    original_role = original_params.get("role")

    if "role" not in raw_settings.get("params", {}):
        raise ValueError("Snowflake connection has no role field to temporarily blank")

    raw_settings["params"]["role"] = ""
    settings.save()
    try:
        return connection.get_info().get_oauth2_credential()
    finally:
        restore_settings = connection.get_settings()
        restore_raw = restore_settings.get_raw()
        restore_raw.setdefault("params", {})["role"] = original_role
        restore_settings.save()


def _get_available_roles(client, connection_name, context):
    try:
        import snowflake.connector
    except ImportError as exc:
        raise ImportError(
            "The plugin code environment needs snowflake-connector-python to query Snowflake roles directly"
        ) from exc

    access_token = _get_oauth_access_token(client, connection_name, context["roleVariableName"])
    if not access_token:
        raise ValueError("No OAuth2 access token is available for connection %s" % connection_name)

    connection = snowflake.connector.connect(**_snowflake_connect_kwargs(context["params"], access_token))
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(AVAILABLE_ROLES_QUERY)
            row = cursor.fetchone()
            return sorted(set(_coerce_roles(row[0] if row else None)), key=str.upper)
        finally:
            cursor.close()
    finally:
        connection.close()


def _get_connection_role_context(client, connection_name):
    if not _connection_exists(client, connection_name):
        raise ValueError("Unknown or non-Snowflake connection: %s" % connection_name)

    params = _connection_params(client, connection_name)
    return {
        "params": params,
        "roleVariableName": _role_variable_name(params),
        "roleIsParameterized": _role_is_parameterized(params)
    }


def _get_roles_for_connection(client, connection_name):
    context = _get_connection_role_context(client, connection_name)
    roles = _get_available_roles(client, connection_name, context)
    context["roleDiscoveryMethod"] = "direct Snowflake OAuth"
    return roles, context


@app.route("/connections")
def list_connections():
    try:
        auth_info = _browser_auth_info()
        with dataiku.WebappImpersonationContext():
            client = dataiku.api_client()
            connections = _list_snowflake_connections(client)
        return jsonify({
            "connections": connections,
            "user": auth_info.get("authIdentifier")
        })
    except Exception as exc:
        return _server_error("Failed to list Snowflake connections", exc)


@app.route("/roles")
def list_roles():
    connection_name = request.args.get("connection", "").strip()
    if not connection_name:
        return _error("Missing connection")

    try:
        with dataiku.WebappImpersonationContext():
            client = dataiku.api_client()
            _, user_properties = _get_user_properties(client)
            roles, context = _get_roles_for_connection(client, connection_name)
        return jsonify({
            "connection": connection_name,
            "roles": roles,
            "currentRole": user_properties.get(context["roleVariableName"]),
            "roleVariableName": context["roleVariableName"],
            "roleIsParameterized": context["roleIsParameterized"],
            "roleDiscoveryMethod": context["roleDiscoveryMethod"]
        })
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _server_error("Failed to list Snowflake roles", exc)


@app.route("/role", methods=["POST"])
def save_role():
    payload = request.get_json(force=True, silent=True) or {}
    connection_name = str(payload.get("connection", "")).strip()
    role_name = str(payload.get("role", "")).strip()

    if not connection_name:
        return _error("Missing connection")
    if not role_name:
        return _error("Missing role")

    try:
        with dataiku.WebappImpersonationContext():
            client = dataiku.api_client()
            roles, context = _get_roles_for_connection(client, connection_name)
            if role_name not in roles:
                return _error("Role is not available for the selected connection", 403)

            _set_only_role_user_property(client, context["roleVariableName"], role_name)

        return jsonify({
            "connection": connection_name,
            "role": role_name,
            "variableName": context["roleVariableName"]
        })
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _server_error("Failed to save Snowflake role", exc)
