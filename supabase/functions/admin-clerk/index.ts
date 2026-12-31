// 管理员维护录入员账号（创建 / 重置密码 / 删除）
// 通过 Auth Admin API 操作用户，避免数据库函数直接写 auth.users / auth.identities。
// 部署：supabase functions deploy admin-clerk --project-ref xutakfxugdbdubtcancc
// 调用：POST /functions/v1/admin-clerk，Header Authorization: Bearer <管理员 access token>

const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const SERVICE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;

const CORS_HEADERS: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

const WEAK_PASSWORDS = new Set([
  "123456",
  "12345678",
  "123456789",
  "password",
  "11111111",
  "88888888",
  "87654321",
]);

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...CORS_HEADERS, "Content-Type": "application/json; charset=utf-8" },
  });
}

function fail(message: string, status = 400): Response {
  return json({ message }, status);
}

function serviceHeaders(extra: Record<string, string> = {}): Record<string, string> {
  return {
    apikey: SERVICE_KEY,
    Authorization: `Bearer ${SERVICE_KEY}`,
    "Content-Type": "application/json",
    ...extra,
  };
}

async function readJson(resp: Response): Promise<any> {
  const text = await resp.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return { message: text };
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// 对幂等的 PATCH/PUT/DELETE 或查询做有限重试，降低网络抖动导致的“改了一半”状态不一致。
async function fetchWithRetry(
  url: string,
  init: RequestInit,
  attempts = 3,
): Promise<Response> {
  let lastError: unknown = null;
  for (let attempt = 0; attempt < attempts; attempt++) {
    try {
      const resp = await fetch(url, init);
      if ((resp.status >= 500 || resp.status === 429) && attempt < attempts - 1) {
        lastError = resp;
        await sleep(300 * (attempt + 1));
        continue;
      }
      return resp;
    } catch (err) {
      lastError = err;
      if (attempt < attempts - 1) await sleep(300 * (attempt + 1));
    }
  }
  if (lastError instanceof Response) return lastError;
  throw lastError instanceof Error ? lastError : new Error("请求失败");
}

function errorMessage(data: any, fallback: string): string {
  return (
    data?.message ||
    data?.msg ||
    data?.error_description ||
    data?.error ||
    fallback
  );
}

function validatePassword(password: string, label: string): string {
  if (password.length < 8 || password.length > 72) {
    return `${label}长度需在 8 到 72 位之间`;
  }
  if (WEAK_PASSWORDS.has(password.toLowerCase())) {
    return "不能使用常见弱密码，请设置更复杂的密码";
  }
  return "";
}

function jwtIssuedAt(token: string): number {
  try {
    const part = String(token || "").split(".")[1] || "";
    const b64 = part.replace(/-/g, "+").replace(/_/g, "/");
    const padded = b64 + "=".repeat((4 - (b64.length % 4)) % 4);
    const payload = JSON.parse(atob(padded));
    const iat = Number(payload?.iat || 0);
    return Number.isFinite(iat) ? iat : 0;
  } catch (_e) {
    return 0;
  }
}

// 校验调用者：有效的 Supabase 登录用户，且在 app_admins 中角色为 admin；
// 同时执行与数据库 is_admin() 一致的规则：15 分钟令牌窗口、密码锁定、改密后旧令牌立即失效。
async function requireAdmin(req: Request): Promise<{ email: string } | Response> {
  const auth = req.headers.get("Authorization") || "";
  const token = auth.replace(/^Bearer\s+/i, "").trim();
  if (!token) return fail("缺少登录凭证，请重新登录", 401);

  const nowSec = Math.floor(Date.now() / 1000);
  const issuedAt = jwtIssuedAt(token);
  if (!issuedAt || nowSec - issuedAt > 900 || issuedAt > nowSec + 60) {
    return fail("登录已过期，请重新登录", 401);
  }

  const userResp = await fetch(`${SUPABASE_URL}/auth/v1/user`, {
    headers: {
      apikey: SERVICE_KEY,
      Authorization: `Bearer ${token}`,
    },
  });
  if (!userResp.ok) return fail("登录已过期，请重新登录", 401);
  const user = await readJson(userResp);
  const email = String(user?.email || "").trim().toLowerCase();
  if (!email) return fail("登录已过期，请重新登录", 401);

  const adminResp = await fetch(
    `${SUPABASE_URL}/rest/v1/app_admins?select=email,role,password_locked,credentials_changed_at&role=eq.admin&email=eq.${encodeURIComponent(email)}&limit=1`,
    { headers: serviceHeaders() },
  );
  if (!adminResp.ok) return fail("无法校验管理员权限", 500);
  const admins = await readJson(adminResp);
  if (!Array.isArray(admins) || admins.length === 0) {
    return fail("仅管理员可维护录入员账号", 403);
  }
  const admin = admins[0];
  if (admin.password_locked) {
    return fail("账号已锁定，请联系管理员", 403);
  }
  if (admin.credentials_changed_at) {
    const changedSec = new Date(admin.credentials_changed_at).getTime() / 1000;
    if (!Number.isFinite(changedSec) || issuedAt < Math.ceil(changedSec)) {
      return fail("登录凭证已失效，请重新登录", 401);
    }
  }
  return { email };
}

async function findAuthUserByEmail(email: string): Promise<any | null> {
  const target = email.trim().toLowerCase();
  for (let page = 1; page <= 20; page++) {
    const resp = await fetch(
      `${SUPABASE_URL}/auth/v1/admin/users?page=${page}&per_page=200`,
      { headers: serviceHeaders() },
    );
    if (!resp.ok) throw new Error("读取登录用户列表失败");
    const data = await readJson(resp);
    const users: any[] = Array.isArray(data?.users) ? data.users : [];
    const found = users.find((u) => String(u?.email || "").toLowerCase() === target);
    if (found) return found;
    if (users.length < 200) break;
  }
  return null;
}

async function getClerkByUsername(username: string): Promise<any | null> {
  const u = username.trim().toLowerCase();
  const resp = await fetch(
    `${SUPABASE_URL}/rest/v1/app_admins?select=email,username,province_id,role,password_locked,credentials_changed_at&role=eq.clerk&username=eq.${encodeURIComponent(u)}&limit=1`,
    { headers: serviceHeaders() },
  );
  if (!resp.ok) throw new Error("读取录入员账号信息失败");
  const rows = await readJson(resp);
  return Array.isArray(rows) && rows.length ? rows[0] : null;
}

async function getProvince(provinceId: number): Promise<any | null> {
  const resp = await fetch(
    `${SUPABASE_URL}/rest/v1/provinces?select=id,name,code,region_code&id=eq.${provinceId}&limit=1`,
    { headers: serviceHeaders() },
  );
  if (!resp.ok) throw new Error("读取省份信息失败");
  const rows = await readJson(resp);
  return Array.isArray(rows) && rows.length ? rows[0] : null;
}

function regionCode(province: any): string {
  const code = String(province?.region_code || "").trim();
  return /^\d{2}$/.test(code) ? code : "";
}

async function handleCreate(body: any): Promise<Response> {
  const provinceId = Number(body.provinceId || 0);
  const password = String(body.password || "");
  if (!provinceId) return fail("请选择要分配录入员账号的省份");
  const pwdError = validatePassword(password, "初始密码");
  if (pwdError) return fail(pwdError);

  const province = await getProvince(provinceId);
  if (!province) return fail("省份不存在");
  const code = regionCode(province);
  if (!/^\d{2}$/.test(code)) return fail("该省份缺少有效的行政区划代码，无法生成用户名");

  const username = code;
  const email = `clerk${username}@zyp101.github.io`.toLowerCase();

  // app_admins 中是否已占用该省份 / 用户名 / 邮箱
  const dupCheck = await fetch(
    `${SUPABASE_URL}/rest/v1/app_admins?select=email,role,province_id,username&role=eq.clerk&or=(province_id.eq.${provinceId},username.eq.${username},email.eq.${email})&limit=1`,
    { headers: serviceHeaders() },
  );
  if (!dupCheck.ok) return fail("检查重复录入员账号失败", 500);
  const dupRows = await readJson(dupCheck);
  if (Array.isArray(dupRows) && dupRows.length > 0) {
    return fail(`该省份已存在录入员账号（用户名 ${username}），请勿重复创建`);
  }

  const existing = await findAuthUserByEmail(email);
  if (existing) {
    return fail(`用户名 ${username} 对应的登录账号已存在，请先在 Supabase Authentication 中清理后再创建`);
  }

  const createResp = await fetch(`${SUPABASE_URL}/auth/v1/admin/users`, {
    method: "POST",
    headers: serviceHeaders(),
    body: JSON.stringify({
      email,
      password,
      email_confirm: true,
      app_metadata: { role: "clerk", username, province_id: provinceId },
      user_metadata: {
        role: "clerk",
        username,
        province_id: provinceId,
        name: `录入员${username}`,
        email_verified: true,
      },
    }),
  });
  const createData = await readJson(createResp);
  if (!createResp.ok) {
    return fail(errorMessage(createData, "创建登录账号失败"));
  }
  const userId = String(createData?.id || createData?.user?.id || "");
  if (!userId) return fail("创建登录账号失败：未返回用户 ID", 500);

  const insertResp = await fetch(`${SUPABASE_URL}/rest/v1/app_admins`, {
    method: "POST",
    headers: serviceHeaders({ Prefer: "return=representation" }),
    body: JSON.stringify({
      email,
      role: "clerk",
      username,
      province_id: provinceId,
      password_locked: false,
    }),
  });
  if (!insertResp.ok) {
    const insertError = await readJson(insertResp);
    // 回滚已创建的登录账号，避免产生无权限的孤儿账号（网络抖动时最多重试 3 次）。
    await fetchWithRetry(`${SUPABASE_URL}/auth/v1/admin/users/${userId}`, {
      method: "DELETE",
      headers: serviceHeaders(),
    }).catch(() => {});
    return fail(errorMessage(insertError, "写入后台账号信息失败"), 500);
  }

  return json({
    ok: true,
    role: "clerk",
    username,
    province_id: provinceId,
    province_code: code,
    province_name: province.name,
  });
}

async function handleReset(body: any): Promise<Response> {
  const username = String(body.username || "").trim().toLowerCase();
  const password = String(body.password || "");
  if (!username) return fail("请选择要重置密码的录入员账号");
  const pwdError = validatePassword(password, "新密码");
  if (pwdError) return fail(pwdError);

  const clerk = await getClerkByUsername(username);
  if (!clerk) return fail(`未找到用户名 ${username} 的录入员账号`);

  const authUser = await findAuthUserByEmail(String(clerk.email || ""));
  if (!authUser) return fail(`录入员 ${username} 对应的登录账号不存在`);

  // 先把后台状态写入“凭证已变更”，立即吊销旧令牌；写入失败则不动密码，管理员可直接重试。
  const now = new Date(Math.floor(Date.now() / 1000) * 1000).toISOString();
  const markUrl = `${SUPABASE_URL}/rest/v1/app_admins?role=eq.clerk&username=eq.${encodeURIComponent(username)}`;
  const markResp = await fetchWithRetry(markUrl, {
    method: "PATCH",
    headers: serviceHeaders({ Prefer: "return=minimal" }),
    body: JSON.stringify({ credentials_changed_at: now, password_locked: false }),
  });
  if (!markResp.ok) {
    return fail("更新账号状态失败，密码未修改，请重试", 500);
  }

  const updateResp = await fetchWithRetry(
    `${SUPABASE_URL}/auth/v1/admin/users/${authUser.id}`,
    {
      method: "PUT",
      headers: serviceHeaders(),
      body: JSON.stringify({ password }),
    },
  );
  const updateData = await readJson(updateResp);
  if (!updateResp.ok) {
    // 密码未改成功：尽量恢复原凭证状态，避免把旧会话无谓踢出；恢复失败也只是要求重新登录。
    await fetchWithRetry(markUrl, {
      method: "PATCH",
      headers: serviceHeaders({ Prefer: "return=minimal" }),
      body: JSON.stringify({
        credentials_changed_at: clerk.credentials_changed_at ?? null,
        password_locked: Boolean(clerk.password_locked),
      }),
    }).catch(() => {});
    return fail(errorMessage(updateData, "重置密码失败，请重试"));
  }

  // 尝试注销该用户全部登录会话；旧 access token 已被 credentials_changed_at 立即拒绝。
  await fetchWithRetry(`${SUPABASE_URL}/auth/v1/admin/users/${authUser.id}/logout`, {
    method: "POST",
    headers: serviceHeaders(),
  }).catch(() => {});

  return json({
    ok: true,
    username: clerk.username,
    province_id: clerk.province_id,
  });
}

async function handleDelete(body: any): Promise<Response> {
  const username = String(body.username || "").trim().toLowerCase();
  if (!username) return fail("请输入要删除的录入员用户名");

  const clerk = await getClerkByUsername(username);
  if (!clerk) return fail(`未找到用户名 ${username} 的录入员账号`);

  const email = String(clerk.email || "").toLowerCase();
  const authUser = await findAuthUserByEmail(email);
  if (authUser) {
    const delResp = await fetchWithRetry(`${SUPABASE_URL}/auth/v1/admin/users/${authUser.id}`, {
      method: "DELETE",
      headers: serviceHeaders(),
    });
    if (!delResp.ok && delResp.status !== 404) {
      const delData = await readJson(delResp);
      return fail(errorMessage(delData, "删除登录账号失败，请重试"));
    }
  }

  const delAdminResp = await fetchWithRetry(
    `${SUPABASE_URL}/rest/v1/app_admins?role=eq.clerk&email=eq.${encodeURIComponent(email)}`,
    { method: "DELETE", headers: serviceHeaders({ Prefer: "return=minimal" }) },
  );
  if (!delAdminResp.ok) {
    const err = await readJson(delAdminResp);
    return fail(
      "登录账号已删除，但后台账号记录清理失败，请再次点击删除完成清理：" +
        errorMessage(err, "删除后台账号记录失败"),
      500,
    );
  }

  return json({
    ok: true,
    username: clerk.username,
    province_id: clerk.province_id,
  });
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: CORS_HEADERS });
  }
  if (req.method !== "POST") return fail("仅支持 POST 请求", 405);

  try {
    const authResult = await requireAdmin(req);
    if (authResult instanceof Response) return authResult;

    const body = await readJson(req);
    if (!body || typeof body !== "object") return fail("请求格式不正确");
    const action = String(body.action || "").trim();

    if (action === "create") return await handleCreate(body);
    if (action === "reset") return await handleReset(body);
    if (action === "delete") return await handleDelete(body);
    return fail("不支持的操作类型");
  } catch (err) {
    console.error("admin-clerk error", err);
    return fail("服务器处理失败，请稍后重试", 500);
  }
});
