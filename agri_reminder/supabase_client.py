"""Supabase REST API 客户端（PostgREST）。"""
from __future__ import annotations

from typing import Any

import requests


class SupabaseError(RuntimeError):
    pass


class SupabaseClient:
    def __init__(self, url: str, key: str, timeout: int = 30):
        self.url = url.rstrip("/")
        self.key = key
        self.timeout = timeout
        self.session = requests.Session()

    def _headers(self, extra: dict | None = None) -> dict:
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json_body: Any = None,
        headers: dict | None = None,
    ) -> Any:
        url = f"{self.url}{path}"
        try:
            resp = self.session.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=self._headers(headers),
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise SupabaseError(f"Supabase 请求失败：{exc}") from exc
        if resp.status_code >= 400:
            raise SupabaseError(
                f"Supabase {method} {path} 返回 {resp.status_code}: {resp.text[:1000]}"
            )
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text

    def select(
        self,
        table: str,
        columns: str = "*",
        *,
        params: dict | None = None,
        paginate: bool = True,
        page_size: int = 1000,
    ) -> list[dict]:
        base_params = dict(params or {})
        base_params["select"] = columns
        if not paginate:
            return self.request("GET", f"/rest/v1/{table}", params=base_params) or []

        rows: list[dict] = []
        offset = 0
        while True:
            query = dict(base_params)
            query["limit"] = page_size
            query["offset"] = offset
            page = self.request("GET", f"/rest/v1/{table}", params=query) or []
            if not isinstance(page, list):
                raise SupabaseError(f"Supabase select {table} 返回非数组")
            rows.extend(page)
            if len(page) < page_size:
                break
            offset += page_size
        return rows

    def rpc(self, name: str, payload: dict | None = None) -> Any:
        return self.request("POST", f"/rest/v1/rpc/{name}", json_body=payload or {})

    def upsert(
        self,
        table: str,
        rows: list[dict],
        on_conflict: str,
    ) -> Any:
        if not rows:
            return None
        return self.request(
            "POST",
            f"/rest/v1/{table}",
            params={"on_conflict": on_conflict},
            json_body=rows,
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )

    def patch(self, table: str, filters: dict, payload: dict) -> Any:
        return self.request(
            "PATCH",
            f"/rest/v1/{table}",
            params=filters,
            json_body=payload,
            headers={"Prefer": "return=representation"},
        )

    def delete(self, table: str, filters: dict) -> Any:
        return self.request("DELETE", f"/rest/v1/{table}", params=filters)