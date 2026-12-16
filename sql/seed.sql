-- Complaint Desk: sample data. Every person, number and company is made up.
-- Times are relative to now(), so the outage ETA is always in the future.
insert into customers
  (name, phone, cnic, email, area, plan, monthly_fee)
values
  ('Ahmed Raza', '0300-0000101', '42101-0000001-1', 'ahmed@example.com',
   'Gulshan-e-Iqbal', 'Fiber 20 Mbps', 3500),
  ('Ayesha Siddiqui', '0300-0000102', '42101-0000002-2', 'ayesha@example.com',
   'Gulshan-e-Iqbal', 'Fiber 50 Mbps', 5500),
  ('Danish Hussain', '0300-0000103', '42101-0000003-3', 'danish@example.com',
   'Gulshan-e-Iqbal', 'Fiber 20 Mbps', 3500),
  ('Fatima Malik', '0300-0000104', '35202-0000004-4', 'fatima@example.com',
   'Johar Town', 'Fiber 50 Mbps', 5500),
  ('Usman Tariq', '0300-0000105', '35202-0000005-5', 'usman@example.com',
   'Johar Town', 'Fiber 100 Mbps', 8500),
  ('Sana Iqbal', '0300-0000106', '35202-0000006-6', 'sana@example.com',
   'Johar Town', 'Fiber 20 Mbps', 3500),
  ('Hamza Qureshi', '0300-0000107', '61101-0000007-7', 'hamza@example.com',
   'G-11', 'Fiber 50 Mbps', 5500),
  ('Zainab Abbasi', '0300-0000108', '61101-0000008-8', 'zainab@example.com',
   'G-11', 'Fiber 50 Mbps', 5500);
insert into outages (area, started_at, eta, status, note) values
  ('Gulshan-e-Iqbal', now() - interval '2 hours', now() + interval '3 hours',
   'active', 'Fibre cut on the main road. Repair crew on site.'),
  ('G-11', now() - interval '3 days', now() - interval '2 days',
   'resolved', 'Power failure at the exchange.');
insert into tickets
  (customer_id, category, status, summary, outage_id, created_at, updated_at)
values
  (1, 'no_internet', 'open', 'No internet since this morning.', 1,
   now() - interval '90 minutes', now() - interval '90 minutes'),
  (4, 'slow_speed', 'in_progress', 'Speed drops to 2 Mbps every evening.',
   null, now() - interval '2 days', now() - interval '1 day'),
  (7, 'billing', 'open', 'Charged twice this month.', null,
   now() - interval '1 day', now() - interval '1 day'),
  (8, 'no_internet', 'resolved', 'Down during the exchange power failure.',
   2, now() - interval '3 days', now() - interval '2 days');
insert into ticket_events (ticket_id, at, kind, note) values
  (1001, now() - interval '90 minutes', 'opened', 'Opened by chat.'),
  (1001, now() - interval '90 minutes', 'linked_outage', 'Linked to outage 1.'),
  (1002, now() - interval '2 days', 'opened', 'Opened by chat.'),
  (1003, now() - interval '1 day', 'opened', 'Opened by chat.'),
  (1004, now() - interval '3 days', 'opened', 'Opened by chat.'),
  (1004, now() - interval '2 days', 'resolved', 'Exchange power restored.');
