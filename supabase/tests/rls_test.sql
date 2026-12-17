-- RLS isolation test. Run on a scratch database after the migrations (roles anon/authenticated must exist):
--   psql -f supabase/tests/rls_test.sql   -> every 'B:' line must end in an ERROR or 'UPDATE 0'
\set ON_ERROR_STOP 0
begin; set local role anon; set local request.headers = '{"x-device-key":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}';
insert into devices(key_hash) values (encode(sha256('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'::bytea),'hex'));
insert into sessions(device_id, link) select current_device_id(), 'usb'; commit;
begin; set local role anon; set local request.headers = '{"x-device-key":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}';
insert into devices(key_hash) values (encode(sha256('bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'::bytea),'hex')); commit;
select id as a_sess from sessions \gset
select id as a_dev from devices where key_hash = encode(sha256('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'::bytea),'hex') \gset
begin; set local role anon; set local request.headers = '{"x-device-key":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}';
select 'B: readings into A session with own device id'; insert into readings(session_id, device_id, t_ms, bend, raw, touch, exercise) values (:'a_sess', current_device_id(), 1, 5, 40000, false, 'flex'); rollback;
begin; set local role anon; set local request.headers = '{"x-device-key":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}';
select 'B: readings with A device id'; insert into readings(session_id, device_id, t_ms, bend, raw, touch, exercise) values (:'a_sess', :'a_dev', 1, 5, 40000, false, 'flex'); rollback;
begin; set local role anon; set local request.headers = '{"x-device-key":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}';
select 'B: session for A device'; insert into sessions(device_id, link) values (:'a_dev', 'usb'); rollback;
begin; set local role anon; set local request.headers = '{"x-device-key":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}';
select 'B: update A session'; update sessions set reps = 99 where id = :'a_sess'; select 'B: move session device_id col (no grant)'; update sessions set device_id = current_device_id(); rollback;
begin; set local role anon; set local request.reheaders = ''; set local request.headers = ''; select 'empty header sees', count(*) from devices; rollback;
begin; set local role anon; select 'no header: register'; insert into devices(key_hash) values (repeat('d',64)); rollback;
select 'A session reps still', reps from sessions;
