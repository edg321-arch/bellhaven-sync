"""Thin client for the CRM sandbox API. All reads and writes go through here."""
import requests

from . import config


class CRMError(RuntimeError):
    pass


class CRM:
    def __init__(self, api_url=None, token=None, on_write=None):
        self.api_url = (api_url or config.API_URL).rstrip("/")
        token = token or config.CRM_TOKEN
        if not token:
            raise CRMError("BELLHAVEN_CRM_TOKEN is not set (put it in .env)")
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"
        self.on_write = on_write  # callback(method, path, body, status, response) for the audit log

    def _request(self, method, path, **kwargs):
        resp = self.session.request(method, self.api_url + path, timeout=30, **kwargs)
        try:
            data = resp.json()
        except ValueError:
            data = resp.text
        if method != "GET" and self.on_write:
            self.on_write(method, path, kwargs.get("json"), resp.status_code, data)
        if resp.status_code >= 400:
            raise CRMError(f"{method} {path} -> {resp.status_code}: {data}")
        return data

    @staticmethod
    def _rows(data):
        """The list endpoints may return a bare list or wrap it in an envelope."""
        if isinstance(data, list):
            return data
        for key in ("items", "results", "data", "accounts", "contacts"):
            if isinstance(data.get(key), list):
                return data[key]
        raise CRMError(f"unrecognised list response: {list(data)[:8]}")

    def _list_all(self, path, **params):
        rows, page, page_size = [], 1, 100
        while True:
            batch = self._rows(self._request("GET", path, params={**params, "page": page, "page_size": page_size}))
            new = [r for r in batch if r not in rows]
            rows.extend(new)
            # Stop on a short page, or when the server ignores paging and repeats itself.
            if len(batch) < page_size or not new:
                return rows
            page += 1

    def me(self):
        return self._request("GET", "/me")

    def list_accounts(self, **filters):
        return self._list_all("/accounts", **filters)

    def get_account(self, account_id):
        return self._request("GET", f"/accounts/{account_id}")

    def update_account(self, account_id, fields):
        return self._request("PATCH", f"/accounts/{account_id}", json=fields)

    def create_account(self, fields):
        return self._request("POST", "/accounts", json=fields)

    def list_contacts(self, **filters):
        return self._list_all("/contacts", **filters)


# --- Account field access -------------------------------------------------
# Short names used in the code -> what the CRM calls the field.
FIELDS = {"id": "account_id", "street": "billing_street", "city": "billing_city",
          "state": "billing_state", "zip": "billing_zip"}


def key(field):
    return FIELDS.get(field, field)


def val(account, field, default=""):
    value = account.get(key(field))
    return default if value is None else value


def money(account, field):
    try:
        return float(val(account, field, 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def has_billing_hold(account):
    """The SOP test: revenue history AND outstanding AR > 0 means do not re-parent."""
    return money(account, "lifetime_revenue") > 0 and money(account, "outstanding_ar") > 0
