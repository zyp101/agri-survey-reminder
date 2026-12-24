"""构建 GitHub Pages 静态文件：docs/index.html、admin.html、unsubscribe.html、data.json、config.js。"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT, get_env, load_env
from .supabase_client import SupabaseClient

DOCS_DIR = ROOT / "docs"
WEB_DIR = ROOT / "web"
SEED_FILE = ROOT / "data" / "seed_anhui.json"


def fetch_data() -> dict:
    load_env()
    url = get_env("SUPABASE_URL")
    service_key = get_env("SUPABASE_SERVICE_ROLE_KEY")
    if url and service_key:
        sb = SupabaseClient(url, service_key)
        provinces = sb.select(
            "provinces",
            "id,name,code,active,sort_order",
            params={"order": "sort_order.asc,id.asc"},
        )
        survey_types = sb.select(
            "survey_types",
            "id,name,code,active,sort_order",
            params={"order": "sort_order.asc,id.asc"},
        )
        tasks = sb.select(
            "tasks",
            "id,province_id,survey_type_id,table_no,name,content,period,table_type,unit,exempt,default_city_md,default_province_md,sort_order,active",
            params={"order": "sort_order.asc,id.asc"},
        )
        inheritance = sb.select(
            "task_inheritance",
            "province_id,survey_type_id,source_province_id,source_survey_type_id",
            params={"order": "province_id.asc,survey_type_id.asc"},
        )
        schedules = sb.select(
            "province_schedules",
            "province_id,task_id,city_md,province_md,exempt_override,note",
            params={"order": "province_id.asc,task_id.asc"},
        )
        return {
            "survey_types": survey_types,
            "provinces": provinces,
            "tasks": tasks,
            "task_inheritance": inheritance,
            "province_schedules": schedules,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    if not SEED_FILE.exists():
        raise RuntimeError(
            "未配置 SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY，且找不到 data/seed_anhui.json"
        )
    data = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    data["generated_at"] = datetime.now(timezone.utc).isoformat()
    return data


def main() -> None:
    load_env()
    data = fetch_data()
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / "data.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    # 供本地直接双击 index.html 时兜底（file:// 下 fetch 本地 JSON 常被浏览器拦截）
    fallback_js = (
        "window.APP_DATA_FALLBACK = "
        + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
        + ";\n"
    )
    (DOCS_DIR / "data.js").write_text(fallback_js, encoding="utf-8")

    config = {
        "supabaseUrl": (get_env("SUPABASE_URL") or "").rstrip("/"),
        "supabaseAnonKey": get_env("SUPABASE_ANON_KEY") or "",
        "publicSiteUrl": (get_env("PUBLIC_SITE_URL") or "https://zyp101.github.io").rstrip("/"),
    }
    (DOCS_DIR / "config.js").write_text(
        "window.APP_CONFIG = "
        + json.dumps(config, ensure_ascii=False, indent=2)
        + ";\n",
        encoding="utf-8",
    )

    for name in ("index.html", "admin.html", "unsubscribe.html", "confirm.html"):
        src = WEB_DIR / name
        if not src.exists():
            raise RuntimeError(f"缺少页面模板：{src}")
        shutil.copyfile(src, DOCS_DIR / name)

    print(
        f"✅ 站点已生成：provinces={len(data.get('provinces', []))}, "
        f"tasks={len(data.get('tasks', []))}, docs={DOCS_DIR}"
    )


if __name__ == "__main__":
    main()