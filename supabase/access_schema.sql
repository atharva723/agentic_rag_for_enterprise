-- NovaRetail IT Support Copilot: who may do what. Roles, live sign-ins, and the functions staff and admins use.
--
-- How to use: Supabase dashboard > SQL Editor > New query > paste this whole file > Run (after schema.sql). Safe to run again.
-- The app refuses every signed-in request until this has run. Then make yourself the first admin (your own email):
--
--   insert into public.user_roles (user_id, role) select id, 'admin' from auth.users where email = 'you@example.com'
--   on conflict (user_id) do update set role = excluded.role;
--
-- Lost your authenticator app and no other admin can help? Run this, then sign in and set it up again:
--   delete from auth.mfa_factors where user_id = (select id from auth.users where email = 'you@example.com');
--
-- Roles: no row = user. The API cannot read or write these tables at all. Only the functions below touch them, and each
-- one checks who is asking, so the database refuses even if a route in the app forgot to.
--
-- A person asks for staff access, and an admin approves or rejects it. Only admins need two-step sign-in (an
-- authenticator app). Every change to a role, by the app or by hand here, is written to role_log.

create schema if not exists private;  -- not exposed by the API

create table if not exists public.user_roles (
  user_id    uuid primary key references auth.users (id) on delete cascade,
  role       text not null check (role in ('staff', 'admin')),
  granted_by uuid,  -- the admin who gave it (empty = set by hand in the SQL editor)
  granted_at timestamptz not null default now()
);
alter table public.user_roles enable row level security;  -- and no policy
revoke all on public.user_roles from anon, authenticated, service_role;

-- One row for each person who has asked for staff access.
create table if not exists public.role_requests (
  user_id      uuid primary key references auth.users (id) on delete cascade,
  status       text not null default 'pending' check (status in ('pending', 'approved', 'rejected')),
  requested_at timestamptz not null default now(),
  decided_at   timestamptz
);
alter table public.role_requests enable row level security;
revoke all on public.role_requests from anon, authenticated, service_role;

-- The history: requests, rejections and role changes. Nothing edits it. Ids only (no emails), and no foreign keys, so deleting an
-- account leaves the record of who gave it what.
create table if not exists public.role_log (
  id      bigint generated always as identity primary key,
  at      timestamptz not null default now(),
  action  text not null,  -- 'requested', 'rejected', or 'made user' / 'made staff' / 'made admin'
  user_id uuid not null,  -- whose role
  by_id   uuid            -- who did it. Empty = outside the app (this SQL editor, or an account being deleted)
);
alter table public.role_log enable row level security;
revoke all on public.role_log from anon, authenticated, service_role;

-- Every change to user_roles is logged, however it is made.
create or replace function private.log_role() returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  if tg_op = 'DELETE' then
    insert into public.role_log (action, user_id, by_id) values ('made user', old.user_id, auth.uid());
  else
    insert into public.role_log (action, user_id, by_id) values ('made ' || new.role, new.user_id, auth.uid());
  end if;
  return null;
end;
$$;

drop trigger if exists log_role on public.user_roles;
create trigger log_role after insert or update or delete on public.user_roles
  for each row execute function private.log_role();

-- Helpers ------------------------------------------------------------------------------------------------------------

-- Is this sign-in still good? A token lasts until it expires, but signing out, a suspension or a deletion ends it here at once.
create or replace function private.live() returns boolean
language sql stable security definer set search_path = ''
as $$
  select exists (
    select 1 from auth.sessions s join auth.users u on u.id = s.user_id
    where s.id = nullif(auth.jwt() ->> 'session_id', '')::uuid
      and s.user_id = auth.uid()
      and (s.not_after is null or s.not_after > now())
      and (u.banned_until is null or u.banned_until <= now())
      and u.deleted_at is null
  )
$$;

create or replace function private.my_role() returns text
language sql stable security definer set search_path = ''
as $$ select coalesce((select role from public.user_roles where user_id = auth.uid()), 'user') $$;

create or replace function private.need_live() returns void
language plpgsql stable security definer set search_path = ''
as $$
begin
  if not private.live() then
    raise sqlstate 'PT401' using message = 'Your sign-in has ended. Please sign in again.';  -- PT401 = HTTP 401
  end if;
end;
$$;

-- Stops the call unless the sign-in is live and has one of these roles. An admin must also have passed two-step sign-in (aal2).
create or replace function private.need(variadic roles text[]) returns void
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need_live();
  if not private.my_role() = any (roles) then
    raise sqlstate 'PT403' using message = 'You do not have permission to do this.';
  end if;
  if private.my_role() = 'admin' and coalesce(auth.jwt() ->> 'aal', '') <> 'aal2' then
    raise sqlstate 'PT403' using message = 'Finish two-step sign-in first.';
  end if;
end;
$$;

-- What a signed-in person may ask about themselves ------------------------------------------------------------------

create or replace function public.my_access() returns jsonb
language sql stable security definer set search_path = ''
as $$
  select jsonb_build_object(
    'live', private.live(),
    'role', private.my_role(),
    'only_admin', private.my_role() = 'admin' and (select count(*) from public.user_roles where role = 'admin') = 1
  )
$$;

create or replace function public.my_sessions() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need_live();
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', s.id,
      'current', s.id = (auth.jwt() ->> 'session_id')::uuid,
      'created_at', s.created_at,
      'last_seen', coalesce(s.refreshed_at at time zone 'utc', s.updated_at, s.created_at),
      'device', s.user_agent,
      'ip', host(s.ip)
    ) order by coalesce(s.refreshed_at at time zone 'utc', s.updated_at, s.created_at) desc)
    from auth.sessions s
    where s.user_id = auth.uid() and (s.not_after is null or s.not_after > now())
  ), '[]'::jsonb);
end;
$$;

create or replace function public.end_session(p_session uuid) returns boolean
language plpgsql security definer set search_path = ''
as $$
begin
  perform private.need_live();
  delete from auth.sessions where id = p_session and user_id = auth.uid();
  return found;
end;
$$;

create or replace function public.end_all_sessions() returns void
language plpgsql security definer set search_path = ''
as $$
begin
  perform private.need_live();
  delete from auth.sessions where user_id = auth.uid();
end;
$$;

-- Asking for staff access -------------------------------------------------------------------------------------------

-- Your own request, or nothing when you never asked. again_at = when a rejected person may ask again.
create or replace function public.my_staff_request() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need_live();
  return (
    select jsonb_build_object('status', status, 'requested_at', requested_at,
                              'again_at', case when status = 'rejected' then decided_at + interval '7 days' end)
    from public.role_requests where user_id = auth.uid()
  );
end;
$$;

-- Only ever for yourself, and only for staff (never admin). One waiting request each, and none for 7 days after a rejection.
create or replace function public.request_staff_access() returns jsonb
language plpgsql security definer set search_path = ''
as $$
begin
  perform private.need_live();
  if private.my_role() <> 'user' then
    raise sqlstate 'PT409' using message = 'You already have staff access.';
  end if;
  if not exists (select 1 from auth.users where id = auth.uid() and email_confirmed_at is not null) then
    raise sqlstate 'PT403' using message = 'Confirm your email address first.';
  end if;
  if exists (select 1 from public.role_requests where user_id = auth.uid() and status = 'rejected' and decided_at > now() - interval '7 days') then
    raise sqlstate 'PT429' using message = 'Your last request was rejected. You can ask again after 7 days.';
  end if;
  insert into public.role_requests as r (user_id) values (auth.uid())
  on conflict (user_id) do update set status = 'pending', requested_at = now(), decided_at = null
    where r.status <> 'pending';
  if found then
    insert into public.role_log (action, user_id, by_id) values ('requested', auth.uid(), auth.uid());
  end if;
  return public.my_staff_request();
end;
$$;

-- Staff and admins --------------------------------------------------------------------------------------------------

create or replace function public.staff_messages(p_conversation uuid) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need('staff', 'admin');
  return coalesce((
    select jsonb_agg(m order by m.id desc) from (
      select id, role, content, source_used, citations, created_at from public.messages
      where conversation_id = p_conversation order by id desc limit 500
    ) m
  ), '[]'::jsonb);
end;
$$;

create or replace function public.staff_emails() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need('staff', 'admin');
  return coalesce((select jsonb_object_agg(id, email) from auth.users where email is not null), '{}'::jsonb);
end;
$$;

-- Admins only -------------------------------------------------------------------------------------------------------

create or replace function public.admin_users() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need('admin');
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', u.id,
      'email', u.email,
      'role', coalesce(r.role, 'user'),
      'suspended', coalesce(u.banned_until > now(), false),
      'two_step', exists (select 1 from auth.mfa_factors f where f.user_id = u.id and f.status = 'verified'),
      'sessions', (select count(*) from auth.sessions s where s.user_id = u.id),
      'created_at', u.created_at,
      'last_sign_in_at', u.last_sign_in_at
    ) order by u.created_at desc)
    from auth.users u left join public.user_roles r on r.user_id = u.id
    where u.deleted_at is null
  ), '[]'::jsonb);
end;
$$;

-- May the caller manage this account? Never their own, so there is always an admin left who did the change.
create or replace function public.admin_check(p_user uuid) returns void
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need('admin');
  if p_user = auth.uid() then
    raise sqlstate 'PT409' using message = 'You cannot do this to your own account here.';
  end if;
  if not exists (select 1 from auth.users where id = p_user) then
    raise sqlstate 'PT404' using message = 'No such account.';
  end if;
end;
$$;

create or replace function public.admin_set_role(p_user uuid, p_role text) returns void
language plpgsql security definer set search_path = ''
as $$
begin
  perform public.admin_check(p_user);
  if p_role = 'user' then
    delete from public.user_roles where user_id = p_user;
    -- someone whose access was taken away cannot ask for it straight back
    insert into public.role_requests (user_id, status, decided_at) values (p_user, 'rejected', now())
    on conflict (user_id) do update set status = 'rejected', decided_at = now();
  elsif p_role in ('staff', 'admin') then
    insert into public.user_roles (user_id, role, granted_by) values (p_user, p_role, auth.uid())
    on conflict (user_id) do update set role = excluded.role, granted_by = excluded.granted_by, granted_at = now();
    update public.role_requests set status = 'approved', decided_at = now() where user_id = p_user and status = 'pending';
  else
    raise sqlstate 'PT422' using message = 'Choose user, staff or admin.';
  end if;
end;
$$;

create or replace function public.admin_requests() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need('admin');
  return coalesce((
    select jsonb_agg(jsonb_build_object('id', u.id, 'email', u.email, 'requested_at', r.requested_at, 'created_at', u.created_at)
                     order by r.requested_at)
    from public.role_requests r join auth.users u on u.id = r.user_id
    where r.status = 'pending' and (u.banned_until is null or u.banned_until <= now())
  ), '[]'::jsonb);
end;
$$;

-- Approve or reject a waiting request. Approving gives staff, never admin.
create or replace function public.admin_decide(p_user uuid, p_approve boolean) returns void
language plpgsql security definer set search_path = ''
as $$
begin
  perform public.admin_check(p_user);
  update public.role_requests set status = case when p_approve then 'approved' else 'rejected' end, decided_at = now()
  where user_id = p_user and status = 'pending';
  if not found then
    raise sqlstate 'PT409' using message = 'That request is no longer waiting.';
  end if;
  if p_approve then
    insert into public.user_roles (user_id, role, granted_by) values (p_user, 'staff', auth.uid())
    on conflict (user_id) do nothing;
  else
    insert into public.role_log (action, user_id, by_id) values ('rejected', p_user, auth.uid());
  end if;
end;
$$;

-- The newest 30 entries, with emails where the account still exists.
create or replace function public.admin_role_log() returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
  perform private.need('admin');
  return coalesce((
    select jsonb_agg(x order by x.id desc) from (
      select l.id, l.at, l.action, u.email as who, a.email as actor, l.by_id is null as outside
      from public.role_log l
      left join auth.users u on u.id = l.user_id
      left join auth.users a on a.id = l.by_id
      order by l.id desc limit 30
    ) x
  ), '[]'::jsonb);
end;
$$;

create or replace function public.admin_end_sessions(p_user uuid) returns void
language plpgsql security definer set search_path = ''
as $$
begin
  perform public.admin_check(p_user);
  delete from auth.sessions where user_id = p_user;
end;
$$;

-- Saved chats also need a live sign-in, so a signed-out token cannot read them straight from Supabase ------------------

drop policy if exists "live sign-in" on public.conversations;
create policy "live sign-in" on public.conversations as restrictive for all to authenticated
  using ((select private.live())) with check ((select private.live()));

drop policy if exists "live sign-in" on public.messages;
create policy "live sign-in" on public.messages as restrictive for all to authenticated
  using ((select private.live())) with check ((select private.live()));

-- Who may call what --------------------------------------------------------------------------------------------------

revoke all on all functions in schema private from public, anon, authenticated;
grant usage on schema private to authenticated;
grant execute on function private.live() to authenticated;  -- the two policies above call it

revoke all on function
  public.my_access(), public.my_sessions(), public.end_session(uuid), public.end_all_sessions(),
  public.my_staff_request(), public.request_staff_access(),
  public.staff_messages(uuid), public.staff_emails(),
  public.admin_users(), public.admin_check(uuid), public.admin_set_role(uuid, text), public.admin_end_sessions(uuid),
  public.admin_requests(), public.admin_decide(uuid, boolean), public.admin_role_log()
from public, anon;
grant execute on function
  public.my_access(), public.my_sessions(), public.end_session(uuid), public.end_all_sessions(),
  public.my_staff_request(), public.request_staff_access(),
  public.staff_messages(uuid), public.staff_emails(),
  public.admin_users(), public.admin_check(uuid), public.admin_set_role(uuid, text), public.admin_end_sessions(uuid),
  public.admin_requests(), public.admin_decide(uuid, boolean), public.admin_role_log()
to authenticated;

notify pgrst, 'reload schema';

-- Check: 3 rows, each with rls_on = true and policies = 0, and the admins you have (none until you add one) --------------
select c.relname as "table", c.relrowsecurity as rls_on,
       (select count(*) from pg_policies p where p.schemaname = 'public' and p.tablename = c.relname) as policies,
       (select count(*) from public.user_roles where role = 'admin') as admins
from pg_class c
where c.relnamespace = 'public'::regnamespace and c.relname in ('user_roles', 'role_requests', 'role_log')
order by c.relname;
