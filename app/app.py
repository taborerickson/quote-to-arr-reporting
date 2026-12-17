"""Starter app: proves the app can query as itself and as the signed-in user."""

import os
import streamlit as st
from databricks import sql
from databricks.sdk.core import Config

IDENTITY_QUERY = "SELECT current_user() AS identity"

st.set_page_config(page_title="Quote to ARR", layout="wide")

def get_http_path() -> str:
    """Build the SQL warehouse path from the ID supplied by app.yaml."""
    warehouse_id = os.getenv("DATABRICKS_WAREHOUSE_ID")
    if not warehouse_id:
        raise RuntimeError(
            "DATABRICKS_WAREHOUSE_ID is not set. Check the SQL warehouse"
            "resource and app.yaml.")
    return f"/sql/1.0/warehouses/{warehouse_id}"

def fetch_identity(**auth) -> str:
    """Return the identity that Databricks sees for this connection."""
    with sql.connect(
        server_hostname=Config().host.removeprefix("https://"),
        http_path=get_http_path(),
        **auth,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute(IDENTITY_QUERY)
            return cursor.fetchone()[0]

def identity_as_app() -> str:
    """Run the query with the app's own service principal."""
    config = Config()
    return fetch_identity(credentials_provider=lambda: config.authenticate)

def identity_as_user() -> str | None:
    """Run the query with the signed-in user's token, if one was forwarded."""
    token = st.context.headers.get("x-forwarded-access-token")
    if not token:
        return None
    return fetch_identity(access_token=token)

def mask(identity: str) -> str:
    """Shorten an identity so the full value is not shown on screen."""
    return f"{identity[:4]}..." if len(identity) > 4 else "..."

def show_identity(title: str, get_identity) -> str | None:
    """Run one identity check and show the result or the error."""
    st.subheader(title)
    try:
        identity = get_identity()
    except Exception as error:
        st.error(f"Query failed: {type(error).__name__}")
        print(f"{title} failed: {type(error).__name__}: {error}")
        return None
    if identity is None:
        st.warning("No user token received. Check the app's user authorization scope.")
        return None
    st.success(f"Connected as {mask(identity)}")
    return identity

st.title("Quote to ARR")
st.caption("Connection check. All project data is synthetic.")

left, right = st.columns(2)
with left:
    app_identity = show_identity("Query as the app", identity_as_app)
with right:
    user_identity = show_identity("Query as the signed-in user", identity_as_user)

if app_identity and user_identity:
    if app_identity != user_identity:
        st.success("Pass: the two queries ran as different identities.")
    else:
        st.error("Fail: both queries ran as the same identity.")
