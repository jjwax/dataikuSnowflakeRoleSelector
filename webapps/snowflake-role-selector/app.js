(function () {
    const connectionSelect = document.getElementById("connectionSelect");
    const roleSelect = document.getElementById("roleSelect");
    const roleForm = document.getElementById("roleForm");
    const refreshButton = document.getElementById("refreshButton");
    const saveButton = document.getElementById("saveButton");
    const status = document.getElementById("status");
    const currentUser = document.getElementById("currentUser");
    let connectionDetails = {};

    function backendUrl(path) {
        const resolver = window.getWebAppBackendUrl || (window.dataiku && window.dataiku.getWebAppBackendUrl);
        if (!resolver) {
            throw new Error("Dataiku webapp backend URL helper is not available yet.");
        }
        return resolver(path);
    }

    function setStatus(message, type) {
        status.textContent = message || "";
        status.className = type ? `status ${type}` : "status";
    }

    function resetSelect(select, message) {
        select.innerHTML = "";
        const option = document.createElement("option");
        option.value = "";
        option.textContent = message;
        select.appendChild(option);
    }

    function setBusy(isBusy) {
        refreshButton.disabled = isBusy;
        connectionSelect.disabled = isBusy || connectionSelect.options.length <= 1;
        roleSelect.disabled = isBusy || roleSelect.options.length <= 1;
        saveButton.disabled = isBusy || !connectionSelect.value || !roleSelect.value;
    }

    async function requestJson(path, options) {
        const response = await fetch(backendUrl(path), options);
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(payload.error || `Request failed with status ${response.status}`);
        }
        return payload;
    }

    function populateConnections(connections, selectedConnection) {
        connectionDetails = {};
        resetSelect(connectionSelect, "Select a connection");
        connections.forEach((connection) => {
            connectionDetails[connection.name] = connection;
            const option = document.createElement("option");
            option.value = connection.name;
            option.textContent = connection.roleIsParameterized
                ? `${connection.label || connection.name} -> ${connection.roleVariableName}`
                : connection.label || connection.name;
            connectionSelect.appendChild(option);
        });
        if (selectedConnection) {
            connectionSelect.value = selectedConnection;
        }
    }

    function populateRoles(roles, selectedRole) {
        resetSelect(roleSelect, roles.length ? "Select a role" : "No roles returned");
        roles.forEach((role) => {
            const option = document.createElement("option");
            option.value = role;
            option.textContent = role;
            roleSelect.appendChild(option);
        });
        if (selectedRole) {
            roleSelect.value = selectedRole;
        }
    }

    async function loadConnections() {
        setBusy(true);
        setStatus("Loading connections...");
        resetSelect(connectionSelect, "Loading connections...");
        resetSelect(roleSelect, "Select a connection first");

        try {
            const payload = await requestJson("/connections");
            currentUser.textContent = payload.user ? `Signed in as ${payload.user}` : "";
            populateConnections(payload.connections || []);

            setStatus(payload.connections.length ? "" : "No Snowflake connections are available.", payload.connections.length ? "" : "error");
        } catch (error) {
            setStatus(error.message, "error");
        } finally {
            setBusy(false);
        }
    }

    async function loadRoles(connectionName, selectedRole) {
        if (!connectionName) {
            resetSelect(roleSelect, "Select a connection first");
            setBusy(false);
            return;
        }

        setBusy(true);
        setStatus("Loading roles...");
        resetSelect(roleSelect, "Loading roles...");

        try {
            const payload = await requestJson(`/roles?connection=${encodeURIComponent(connectionName)}`);
            populateRoles(payload.roles || [], selectedRole || payload.currentRole);
            if (payload.roles.length) {
                const source = payload.roleDiscoveryMethod || "direct Snowflake OAuth";
                setStatus(`Saving will update ${payload.roleVariableName}. Roles loaded via ${source}.`);
            } else {
                setStatus("No available roles were returned.", "error");
            }
        } catch (error) {
            resetSelect(roleSelect, "Unable to load roles");
            setStatus(error.message, "error");
        } finally {
            setBusy(false);
        }
    }

    connectionSelect.addEventListener("change", () => {
        loadRoles(connectionSelect.value);
    });

    roleSelect.addEventListener("change", () => {
        setBusy(false);
    });

    refreshButton.addEventListener("click", () => {
        if (connectionSelect.value) {
            loadRoles(connectionSelect.value);
        } else {
            loadConnections();
        }
    });

    roleForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        setBusy(true);
        setStatus("Saving role...");

        try {
            const payload = await requestJson("/role", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    connection: connectionSelect.value,
                    role: roleSelect.value
                })
            });
            setStatus(`Saved ${payload.variableName}=${payload.role}`, "success");
        } catch (error) {
            setStatus(error.message, "error");
        } finally {
            setBusy(false);
        }
    });

    loadConnections();
}());
