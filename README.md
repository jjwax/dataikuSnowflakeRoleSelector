# RoleFlake

RoleFlake is a Dataiku DSS plugin webapp that lets a user choose an available Snowflake role and save it to their DSS user properties.

## Component

- Webapp: `Snowflake Role Selector`
- User property written: the user property configured in the Snowflake connection's `role` parameter, such as `SNOWFL_ROLE` for `${userProperty:SNOWFL_ROLE}` or `SNOWFLAKE_ROLE` for `${SNOWFLAKE_ROLE}`

## How it works

1. The backend lists Snowflake connections with `dataiku.api_client().list_connections()`.
2. It inspects each Snowflake connection's `role` parameter.
3. If the role is parameterized, for example `${userProperty:SNOWFLAKE_ROLE}`, the bare user property name is used for saving the selected role.
4. When a connection is selected, it runs:

   ```sql
   SELECT CURRENT_AVAILABLE_ROLES();
   ```

5. Before fetching the OAuth2 credential, the backend creates the configured role user property with a blank value if it does not exist yet.
6. The backend connects directly to Snowflake with `snowflake-connector-python`, using the current user's OAuth2 access token from `client.get_connection(connection_name).get_info().get_oauth2_credential()`.
7. The direct Snowflake connection never passes a `role` parameter, so Snowflake authenticates with the user's default role while `SELECT CURRENT_AVAILABLE_ROLES();` runs.
8. The selected role is validated against the returned roles.
9. The role is saved to the current DSS user's user properties. No connection tracking property is written.

## DSS setup notes

The webapp backend uses `dataiku.WebappImpersonationContext()` so connection access, role lookup, and user property updates run as the browser user. Configure the webapp run-as user's group to impersonate the target users' group in DSS group settings under "Impersonation in webapps".

If DSS refuses to return connection info because the parameterized role variable is unknown, the backend temporarily blanks the Snowflake connection's `role` field, fetches the OAuth2 credential, and restores the original role field in a `finally` block. The backend user therefore needs permission to edit the Snowflake connection, or the variable must be predefined elsewhere in DSS with a blank/default value.

The plugin includes a Python code environment definition requiring `snowflake-connector-python`, `numpy`, and `pandas`. After installing or reloading the plugin, create or update the plugin code environment from the DSS plugin administration page.

The plugin code environment intentionally sets `installCorePackages` to `false`. The webapp backend only needs DSS's built-in `dataiku` module plus the Snowflake connector runtime dependencies; installing DSS core packages can pull old pinned packages such as `pandas==0.23.4`, which fail on modern Python versions.

Reference the saved value as a DSS custom variable using the same variable name configured in the connection role field.
# dataikuSnowflakeRoleSelector
# dataikuSnowflakeRoleSelector
