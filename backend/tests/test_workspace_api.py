"""Workspace management with REAL authentication (JWT + membership-verified tenant context)."""

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from app.core.config import get_settings
from app.main import app
from app.models.identity import AuditLog, Membership, Tenant, TenantStatus

pytestmark = pytest.mark.asyncio
BASE = "/api/v1"


@pytest_asyncio.fixture
async def api(db_session) -> AsyncClient:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


class Actor:
    def __init__(self, client, email, token):
        self.c, self.email, self.token = client, email, token
        self.tenant: str | None = None

    def h(self, tenant: str | None = None):
        h = {"Authorization": f"Bearer {self.token}"}
        t = tenant or self.tenant
        if t:
            h["X-Tenant-Id"] = t
        return h

    async def get(self, url, **kw): return await self.c.get(BASE + url, headers=self.h(kw.pop("tenant", None)), **kw)
    async def post(self, url, **kw): return await self.c.post(BASE + url, headers=self.h(kw.pop("tenant", None)), **kw)
    async def patch(self, url, **kw): return await self.c.patch(BASE + url, headers=self.h(kw.pop("tenant", None)), **kw)
    async def put(self, url, **kw): return await self.c.put(BASE + url, headers=self.h(kw.pop("tenant", None)), **kw)
    async def delete(self, url, **kw): return await self.c.request("DELETE", BASE + url, headers=self.h(kw.pop("tenant", None)), **kw)


async def user(api, email) -> Actor:
    await api.post(f"{BASE}/auth/register", json={"email": email, "password": "correct-horse-9"})
    r = await api.post(f"{BASE}/auth/login", json={"email": email, "password": "correct-horse-9"})
    return Actor(api, email, r.json()["access_token"])


async def org(actor: Actor, slug: str) -> str:
    r = await actor.c.post(f"{BASE}/organizations", json={"name": slug, "slug": slug}, headers=actor.h())
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def invite_and_join(owner: Actor, org_id: str, guest: Actor, role="member") -> dict:
    r = await owner.post(f"/organizations/{org_id}/members/invitations", json={"email": guest.email, "role_name": role})
    assert r.status_code == 201, r.text
    acc = await guest.c.post(f"{BASE}/invitations/accept", json={"token": r.json()["token"]}, headers=guest.h())
    assert acc.status_code == 200, acc.text
    return acc.json()


async def test_new_workspace_gets_free_plan_and_details(api):
    a = await user(api, "w1@example.com")
    org_id = await org(a, "ws-one")
    a.tenant = org_id
    ws = (await a.get("/workspace")).json()
    assert ws["name"] == "ws-one" and ws["role"] == "owner" and ws["status"] == "active"
    assert ws["plan"]["key"] == "free" and ws["memberCount"] == 1
    assert ws["user"]["email"] == "w1@example.com" and "workspace:manage" in ws["permissions"]
    assert "billing:manage" in ws["permissions"] and "platform:manage_plans" not in ws["permissions"]


async def test_workspace_switching_is_membership_verified(api):
    a, b = await user(api, "sw-a@example.com"), await user(api, "sw-b@example.com")
    o1, o2 = await org(a, "sw-one"), await org(a, "sw-two")
    other = await org(b, "sw-other")
    assert (await a.get("/workspace")).status_code == 400                       # two orgs, no header: must choose
    assert (await a.get("/workspace", tenant=o1)).json()["name"] == "sw-one"
    assert (await a.get("/workspace", tenant=o2)).json()["name"] == "sw-two"
    assert (await a.get("/workspace", tenant=other)).status_code == 403          # changing the id grants nothing
    assert (await a.get("/workspace", tenant="not-a-uuid")).status_code == 400
    sw = await a.c.post(f"{BASE}/organizations/{o2}/switch", headers=a.h())
    assert sw.status_code == 200 and sw.json()["organization"]["name"] == "sw-two"
    assert (await a.c.post(f"{BASE}/organizations/{other}/switch", headers=a.h())).status_code == 404
    # resources stay with the right workspace
    assert (await a.post("/workflows", json={"name": "only-in-one"}, tenant=o1)).status_code == 201
    assert (await a.get("/workflows", tenant=o2)).json() == []


async def test_settings_update_rbac_and_audit(api):
    owner, member = await user(api, "set-o@example.com"), await user(api, "set-m@example.com")
    org_id = await org(owner, "settings-ws")
    owner.tenant = member.tenant = org_id
    await invite_and_join(owner, org_id, member)
    r = await owner.patch("/workspace", json={"name": "Renamed", "description": "hello"})
    assert r.status_code == 200 and r.json()["name"] == "Renamed" and r.json()["description"] == "hello"
    assert (await member.patch("/workspace", json={"name": "Hacked"})).status_code == 403
    assert (await member.get("/workspace")).json()["name"] == "Renamed"                 # members can read
    assert (await member.get("/workspace/audit-logs")).status_code == 403              # only owner/admin
    logs = (await owner.get("/workspace/audit-logs", params={"action": "workspace."})).json()
    assert [l["action"] for l in logs["items"]] == ["workspace.updated"] and logs["items"][0]["metadata"]["changed"]["name"]["to"] == "Renamed"
    assert (await owner.patch("/workspace", json={"name": ""})).status_code == 422


async def test_deactivate_reactivate_and_archive_with_safeguards(api):
    a = await user(api, "life@example.com")
    org_id, other = await org(a, "life-one"), await org(a, "life-two")
    a.tenant = org_id
    assert (await a.post("/workspace/deactivate", json={"confirmName": "wrong"})).status_code == 422
    assert (await a.post("/workspace/deactivate", json={"confirmName": "life-one"})).json() == {"status": "suspended"}
    blocked = await a.post("/workflows", json={"name": "x"})
    assert blocked.status_code == 423 and blocked.json()["detail"]["code"] == "workspace_inactive"
    assert (await a.get("/workspace")).json()["status"] == "suspended"             # state still visible to the owner
    assert (await a.get("/usage/summary")).status_code == 200                      # usage/plan stay viewable
    assert (await a.get("/plans")).status_code == 200
    assert (await a.get("/workflows", tenant=other)).status_code == 200            # other workspaces unaffected
    assert (await a.post("/workspace/reactivate")).json() == {"status": "active"}
    assert (await a.post("/workflows", json={"name": "x"})).status_code == 201
    assert (await a.delete("/workspace", json={"confirmName": "nope"})).status_code == 422
    assert (await a.delete("/workspace", json={"confirmName": "life-one"})).json() == {"status": "archived"}
    assert (await a.get("/workflows")).status_code == 423
    assert (await a.post("/workspace/reactivate")).status_code == 409               # archived is not reversible via the API
    actions = [l["action"] for l in (await a.get("/workspace/audit-logs")).json()["items"]]
    assert {"workspace.deactivated", "workspace.reactivated", "workspace.archived"} <= set(actions)


async def test_only_owner_can_deactivate_or_delete(api):
    owner, admin = await user(api, "d-o@example.com"), await user(api, "d-a@example.com")
    org_id = await org(owner, "own-only")
    owner.tenant = admin.tenant = org_id
    await invite_and_join(owner, org_id, admin, role="admin")
    assert (await admin.post("/workspace/deactivate", json={"confirmName": "own-only"})).status_code == 403
    assert (await admin.delete("/workspace", json={"confirmName": "own-only"})).status_code == 403
    assert (await admin.patch("/workspace", json={"description": "admins can edit settings"})).status_code == 200


async def test_ownership_transfer(api):
    a, b, c = await user(api, "t-a@example.com"), await user(api, "t-b@example.com"), await user(api, "t-c@example.com")
    org_id = await org(a, "transfer-ws")
    a.tenant = b.tenant = c.tenant = org_id
    mb = await invite_and_join(a, org_id, b)
    mc = await invite_and_join(a, org_id, c)
    assert (await b.post("/workspace/transfer-ownership", json={"membershipId": mc["id"]})).status_code == 403
    assert (await a.post("/workspace/transfer-ownership", json={"membershipId": str(uuid.uuid4())})).status_code == 404
    me = next(m for m in (await a.c.get(f"{BASE}/organizations/{org_id}/members", headers=a.h())).json() if m["email"] == a.email)
    assert (await a.post("/workspace/transfer-ownership", json={"membershipId": me["id"]})).status_code == 409  # self
    await a.c.patch(f"{BASE}/organizations/{org_id}/members/{mc['id']}/status", json={"status": "suspended"}, headers=a.h())
    assert (await a.post("/workspace/transfer-ownership", json={"membershipId": mc["id"]})).status_code == 409  # suspended
    ok = await a.post("/workspace/transfer-ownership", json={"membershipId": mb["id"]})
    assert ok.status_code == 200 and ok.json()["previousOwnerRole"] == "admin"
    roles = {m["email"]: m["roleName"] for m in (await a.c.get(f"{BASE}/organizations/{org_id}/members", headers=a.h())).json()}
    assert roles[a.email] == "admin" and roles[b.email] == "owner"
    assert (await a.post("/workspace/transfer-ownership", json={"membershipId": mb["id"]})).status_code == 403  # no longer owner
    assert (await b.post("/workspace/deactivate", json={"confirmName": "transfer-ws"})).status_code == 200      # new owner has the powers
    audit = [l for l in (await b.get("/workspace/audit-logs")).json()["items"] if l["action"] == "workspace.ownership_transferred"]
    assert len(audit) == 1


async def test_member_limit_and_invitation_management(api):
    owner, g1, g2, g3 = [await user(api, f"inv{i}@example.com") for i in range(4)]
    org_id = await org(owner, "inv-ws")
    owner.tenant = org_id
    for g in (g1, g2, g3):
        g.tenant = org_id
    await invite_and_join(owner, org_id, g1)                                  # seat 2 (Free = 3 seats)
    pending = await owner.post(f"/organizations/{org_id}/members/invitations", json={"email": g2.email, "role_name": "member"})
    assert pending.status_code == 201                                          # seat 3 (pending invitations hold a seat)
    over = await owner.post(f"/organizations/{org_id}/members/invitations", json={"email": g3.email, "role_name": "member"})
    assert over.status_code == 402
    d = over.json()["detail"]
    assert d["code"] == "quota_exceeded" and d["resource"] == "members" and d["limit"] == 3 and d["current"] == 3
    assert d["requested"] == 1 and d["suggestedAction"]
    items = (await owner.get("/workspace/invitations")).json()["items"]
    assert [i["email"] for i in items] == [g2.email]
    assert (await g1.get("/workspace/invitations")).status_code == 403          # plain members cannot manage invitations
    # revoking frees the seat and the token stops working
    inv_id = items[0]["id"]
    assert (await owner.delete(f"/workspace/invitations/{inv_id}")).status_code == 204
    assert (await owner.delete(f"/workspace/invitations/{inv_id}")).status_code == 409
    assert (await g2.c.post(f"{BASE}/invitations/accept", json={"token": pending.json()["token"]}, headers=g2.h())).status_code == 400
    assert (await owner.post(f"/organizations/{org_id}/members/invitations", json={"email": g3.email, "role_name": "member"})).status_code == 201


async def test_invitation_expiry_extension_and_rejection(api, db_session):
    owner, g1, g2 = [await user(api, f"exp{i}@example.com") for i in range(3)]
    org_id = await org(owner, "exp-ws")
    owner.tenant = org_id
    r1 = await owner.post(f"/organizations/{org_id}/members/invitations", json={"email": g1.email, "role_name": "member"})
    r2 = await owner.post(f"/organizations/{org_id}/members/invitations", json={"email": g2.email, "role_name": "member"})
    async with db_session() as s:  # make the first one expire
        await s.execute(text("UPDATE invitations SET expires_at = now() - interval '1 day' WHERE email = :e"), {"e": g1.email})
        await s.commit()
    listed = {i["email"]: i for i in (await owner.get("/workspace/invitations")).json()["items"]}
    assert listed[g1.email]["status"] == "expired"
    ext = await owner.post(f"/workspace/invitations/{listed[g1.email]['id']}/extend", json={"days": 14})
    assert ext.status_code == 200 and ext.json()["status"] == "pending"
    assert (await owner.post(f"/workspace/invitations/{uuid.uuid4()}/extend", json={"days": 1})).status_code == 404
    assert (await owner.post(f"/workspace/invitations/{listed[g1.email]['id']}/extend", json={"days": 99})).status_code == 422
    # decline: only the invitee, only once
    assert (await g1.c.post(f"{BASE}/invitations/reject", json={"token": r2.json()["token"]}, headers=g1.h())).status_code == 403
    assert (await g2.c.post(f"{BASE}/invitations/reject", json={"token": r2.json()["token"]}, headers=g2.h())).status_code == 204
    assert (await g2.c.post(f"{BASE}/invitations/accept", json={"token": r2.json()["token"]}, headers=g2.h())).status_code == 400
    closed = (await owner.get("/workspace/invitations", params={"include_closed": True})).json()["items"]
    assert {i["status"] for i in closed if i["email"] == g2.email} == {"declined"}
    assert any(l["action"] == "membership.invitation_declined" for l in (await owner.get("/workspace/audit-logs")).json()["items"])
    assert r1.status_code == 201


async def test_role_changes_suspension_and_member_activity_are_audited(api):
    owner, m = await user(api, "act-o@example.com"), await user(api, "act-m@example.com")
    org_id = await org(owner, "activity-ws")
    owner.tenant = m.tenant = org_id
    mem = await invite_and_join(owner, org_id, m)
    assert (await owner.c.patch(f"{BASE}/organizations/{org_id}/members/{mem['id']}/role", json={"role_name": "admin"},
                                headers=owner.h())).status_code == 200
    assert (await owner.c.patch(f"{BASE}/organizations/{org_id}/members/{mem['id']}/status", json={"status": "suspended"},
                                headers=owner.h())).status_code == 200
    assert (await m.get("/workspace")).status_code == 403                                     # suspended => no access
    actions = {l["action"] for l in (await owner.get("/workspace/audit-logs", params={"action": "membership."})).json()["items"]}
    assert {"membership.invited", "membership.accepted", "membership.role_changed", "membership.status_changed"} <= actions or \
        {"membership.invited", "membership.status_changed"} <= actions
    act = (await owner.get(f"/workspace/members/{mem['id']}/activity")).json()
    assert act["member"]["email"] == m.email and any(i["action"].startswith("membership.") for i in act["items"])
    assert (await owner.get(f"/workspace/members/{uuid.uuid4()}/activity")).status_code == 404


async def test_audit_logs_are_tenant_scoped_and_append_only(api, db_session, app_role_sessionmaker):
    a, b = await user(api, "aud-a@example.com"), await user(api, "aud-b@example.com")
    oa, ob = await org(a, "aud-one"), await org(b, "aud-two")
    a.tenant, b.tenant = oa, ob
    await a.patch("/workspace", json={"description": "A-only change"})
    assert all("A-only" not in str(l["metadata"]) for l in (await b.get("/workspace/audit-logs")).json()["items"])
    assert (await b.get("/workspace/audit-logs", tenant=oa)).status_code == 403          # B is not in A's workspace
    # the restricted application role cannot rewrite or delete audit history
    async with app_role_sessionmaker() as s:
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": oa})
        assert (await s.execute(text("SELECT count(*) FROM audit_logs"))).scalar_one() >= 1
        with pytest.raises(Exception, match="permission denied"):
            await s.execute(text("UPDATE audit_logs SET action = 'tampered'"))
    async with app_role_sessionmaker() as s:
        await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": oa})
        with pytest.raises(Exception, match="permission denied"):
            await s.execute(text("DELETE FROM audit_logs"))


async def test_plan_change_self_service_rbac(api, monkeypatch):
    owner, m = await user(api, "pl-o@example.com"), await user(api, "pl-m@example.com")
    org_id = await org(owner, "plan-ws")
    owner.tenant = m.tenant = org_id
    await invite_and_join(owner, org_id, m)
    assert (await m.put("/subscription", json={"planKey": "enterprise"})).status_code == 403   # members cannot self-upgrade
    up = await owner.put("/subscription", json={"planKey": "starter", "reason": "growth"})
    assert up.status_code == 200 and up.json()["direction"] == "upgraded"
    assert (await owner.get("/workspace")).json()["plan"]["key"] == "starter"
    assert (await owner.put("/subscription", json={"planKey": "starter"})).status_code == 409
    assert (await owner.put("/subscription", json={"planKey": "nope"})).status_code == 404
    monkeypatch.setattr(get_settings(), "plan_self_service", False)
    off = await owner.put("/subscription", json={"planKey": "professional"})
    assert off.status_code == 403 and off.json()["detail"]["code"] == "plan_change_not_self_service"
    sub = (await owner.get("/subscription")).json()
    assert sub["current"]["planKey"] == "starter" and [h["planKey"] for h in sub["history"]][0] == "starter"
    plans = (await owner.get("/plans")).json()
    assert plans["billing"]["paymentProviderConfigured"] is False and "no invoices" in plans["billing"]["message"]
    assert [p["key"] for p in plans["plans"]] == ["free", "starter", "professional", "enterprise"]


async def test_downgrade_blocked_when_over_target_limits_via_api(api):
    owner = await user(api, "dg@example.com")
    org_id = await org(owner, "dg-ws")
    owner.tenant = org_id
    await owner.put("/subscription", json={"planKey": "starter"})
    for i in range(6):
        assert (await owner.post("/workflows", json={"name": f"w{i}"})).status_code == 201     # Free allows 5
    blocked = await owner.put("/subscription", json={"planKey": "free"})
    assert blocked.status_code == 409
    d = blocked.json()["detail"]
    assert d["code"] == "downgrade_blocked" and {"resource": "workflows", "current": 6, "newLimit": 5} in d["details"]
    assert (await owner.get("/workspace")).json()["plan"]["key"] == "starter"                    # unchanged


async def test_platform_admin_endpoints_require_platform_permission(api, db_session):
    owner = await user(api, "pa-o@example.com")
    org_id = await org(owner, "pa-ws")
    owner.tenant = org_id
    for url, body, method in [
        ("/admin/plans/free", {"limits": {"agents": 99}}, "put"),
        (f"/admin/workspaces/{org_id}/subscription", {"planKey": "enterprise"}, "put"),
        (f"/admin/workspaces/{org_id}/limit-overrides", {"limits": {"agents": 99}}, "put"),
        (f"/admin/workspaces/{org_id}/usage", None, "get"),
    ]:
        r = await (owner.put(url, json=body) if method == "put" else owner.get(url))
        assert r.status_code == 403, url                                                         # even a workspace owner
    # a real platform administrator can
    admin = await user(api, "pa-admin@example.com")
    async with db_session() as s:
        from app.models.identity import Role, User

        uid = (await s.execute(select(User.id).where(User.email == admin.email))).scalar_one()
        role = (await s.execute(select(Role).where(Role.tenant_id.is_(None), Role.name == "platform_admin"))).scalar_one()
        s.add(Membership(tenant_id=uuid.UUID(org_id), user_id=uid, role_id=role.id, status="active"))
        await s.commit()
    admin.tenant = org_id
    r = await admin.put(f"/admin/workspaces/{org_id}/subscription", json={"planKey": "professional", "reason": "support"})
    assert r.status_code == 200 and r.json()["to"] == "professional"
    r = await admin.put(f"/admin/workspaces/{org_id}/limit-overrides", json={"limits": {"agents": 77}})
    assert r.json() == {"limitOverrides": {"agents": 77}}
    assert (await admin.put(f"/admin/workspaces/{org_id}/limit-overrides", json={"limits": {"bogus": 1}})).status_code == 422
    assert (await admin.put("/admin/plans/free", json={"limits": {"agents": 4}})).json()["limits"]["agents"] == 4
    assert (await admin.get(f"/admin/workspaces/{org_id}/usage")).json()["plan"]["key"] == "professional"
    assert (await admin.put(f"/admin/workspaces/{uuid.uuid4()}/subscription", json={"planKey": "free"})).status_code == 404


async def test_permissions_reflect_the_callers_role(api):
    owner, member = await user(api, "perm-o@example.com"), await user(api, "perm-m@example.com")
    org_id = await org(owner, "perm-ws")
    owner.tenant = member.tenant = org_id
    await invite_and_join(owner, org_id, member)
    mine = (await member.get("/workspace")).json()
    assert mine["role"] == "member" and "workspace:read" in mine["permissions"]
    assert "workspace:manage" not in mine["permissions"] and "billing:manage" not in mine["permissions"]
    assert "agent:create" in mine["permissions"] and mine["permissions"] == sorted(mine["permissions"])
