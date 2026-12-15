-- Sukoon Fiber Customer Care System — synthetic demo seed data
-- Idempotent for local reset: clears only the five application tables.
-- Expected counts: customers 8, outages 2, tickets 4, ticket_events 6, credits 0.

TRUNCATE TABLE credits, ticket_events, tickets, outages, customers RESTART IDENTITY CASCADE;

INSERT INTO customers (id, name, phone, cnic, email, area, plan, monthly_fee) VALUES
    (1, 'Ayesha Khan',     '0300-0000101', '42101-0000001-1', 'ayesha.khan@example.com',     'Gulshan-e-Iqbal', 'Sukoon Home 25',  2500),
    (2, 'Bilal Ahmed',     '0300-0000102', '42101-0000002-2', 'bilal.ahmed@example.com',     'Gulshan-e-Iqbal', 'Sukoon Home 50',  3500),
    (3, 'Sana Malik',      '0300-0000103', '42101-0000003-3', 'sana.malik@example.com',      'DHA Phase 5',     'Sukoon Home 25',  2500),
    (4, 'Hamza Sheikh',    '0300-0000104', '42101-0000004-4', 'hamza.sheikh@example.com',    'Johar Town',      'Sukoon Home 50',  3500),
    (5, 'Zainab Fatima',   '0300-0000105', '42101-0000005-5', 'zainab.fatima@example.com',   'F-11',            'Sukoon Basic 15', 1800),
    (6, 'Usman Tariq',     '0300-0000106', '42101-0000006-6', 'usman.tariq@example.com',     'G-11',            'Sukoon Home 25',  2500),
    (7, 'Maryam Siddiqui', '0300-0000107', '42101-0000007-7', 'maryam.siddiqui@example.com', 'Clifton',         'Sukoon Home 30',  3000),
    (8, 'Ali Raza',        '0300-0000108', '42101-0000008-8', 'ali.raza@example.com',        'G-11',            'Sukoon Basic 15', 1800);

INSERT INTO outages (id, area, started_at, eta, status, note) VALUES
    (1, 'Gulshan-e-Iqbal', now() - interval '2 hours', now() + interval '3 hours', 'active',
        'Fiber cut in Gulshan-e-Iqbal; crews are on site.'),
    (2, 'G-11', now() - interval '2 days', now() - interval '2 days' + interval '4 hours', 'resolved',
        'Resolved fiber fault in G-11.');

INSERT INTO tickets (id, customer_id, category, status, priority, summary, outage_id, created_at, updated_at) VALUES
    (1001, 1, 'no_internet', 'open',        'high',   'Internet down after evening outage in Gulshan-e-Iqbal.', 1, now() - interval '90 minutes', now() - interval '70 minutes'),
    (1002, 4, 'slow_speed',  'in_progress', 'normal', 'Speeds drop sharply in the evening on Wi-Fi.',          NULL, now() - interval '1 day',      now() - interval '20 hours'),
    (1003, 7, 'billing',     'escalated',   'normal', 'Overcharged on monthly bill and requested a review.',   NULL, now() - interval '3 days',     now() - interval '2 days'),
    (1004, 6, 'no_internet', 'resolved',    'normal', 'Internet outage in G-11.',                               2, now() - interval '2 days 1 hour', now() - interval '1 day 22 hours');

INSERT INTO ticket_events (id, ticket_id, at, kind, note) VALUES
    (1, 1001, now() - interval '90 minutes', 'created',       'Ticket opened for no_internet: Internet down after evening outage in Gulshan-e-Iqbal.'),
    (2, 1001, now() - interval '70 minutes', 'outage_linked', 'Linked to active outage 1 in Gulshan-e-Iqbal. Crews dispatched; ETA shared with customer.'),
    (3, 1002, now() - interval '22 hours',   'diagnostic',    'Line check completed; speed profile under review by the field team.'),
    (4, 1002, now() - interval '20 hours',   'in_progress',   'Technician review scheduled; customer asked to monitor evening speeds.'),
    (5, 1003, now() - interval '2 days',     'escalated',     'Billing review escalated to the accounts team for manual adjustment.'),
    (6, 1004, now() - interval '1 day 23 hours', 'resolved',  'Outage 2 resolved; internet service restored and confirmed.');

-- Advance identity sequences past the explicit seed IDs.
SELECT setval(pg_get_serial_sequence('customers', 'id'), (SELECT max(id) FROM customers));
SELECT setval(pg_get_serial_sequence('outages', 'id'), (SELECT max(id) FROM outages));
SELECT setval(pg_get_serial_sequence('tickets', 'id'), (SELECT max(id) FROM tickets));
SELECT setval(pg_get_serial_sequence('ticket_events', 'id'), (SELECT max(id) FROM ticket_events));
