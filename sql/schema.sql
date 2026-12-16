-- Complaint Desk: tables for Sukoon Fiber, a fictional internet provider.
-- Run once on a fresh Neon branch, then run seed.sql.
create table customers (
  id           integer generated always as identity primary key,
  name         text    not null,
  phone        text    not null unique,
  cnic         text    not null unique,
  email        text    not null,
  area         text    not null,
  plan         text    not null,
  monthly_fee  integer not null check (monthly_fee > 0)  -- PKR
);
create table outages (
  id          integer generated always as identity primary key,
  area        text        not null,
  started_at  timestamptz not null default now(),
  eta         timestamptz,              -- null until the crew gives one
  status      text        not null default 'active'
              check (status in ('active', 'resolved')),
  note        text        not null
);
create table tickets (
  id           integer generated always as identity (start with 1001)
               primary key,
  customer_id  integer     not null references customers (id),
  category     text        not null check (category in
               ('no_internet', 'slow_speed', 'billing', 'other')),
  status       text        not null default 'open' check (status in
               ('open', 'in_progress', 'escalated', 'resolved')),
  priority     text        not null default 'normal'
               check (priority in ('normal', 'high')),
  summary      text        not null,
  outage_id    integer     references outages (id),
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);
-- One fault, one ticket: one unresolved ticket per customer per category.
-- The database enforces it, so two requests at the same moment
-- still leave one row.
create unique index one_open_ticket_per_category
  on tickets (customer_id, category)
  where status <> 'resolved';
create table ticket_events (
  id         integer generated always as identity primary key,
  ticket_id  integer     not null references tickets (id),
  at         timestamptz not null default now(),
  kind       text        not null,  -- opened, linked_outage, resolved ...
  note       text        not null
);
create table credits (
  id           integer generated always as identity primary key,
  ticket_id    integer     not null references tickets (id),
  customer_id  integer     not null references customers (id),
  amount       integer     not null check (amount > 0),  -- PKR
  approved_by  text        not null,
  created_at   timestamptz not null default now()
);
