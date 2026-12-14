-- =====================================================================
-- 043_bookmeter_registrations.sql
-- 読書メーターの「登録数」(その本を本棚に登録した人の数) を、本 (ISBN) ごとに保存する。
-- 2日ごとのタスクで scripts/bookmeter_counts.py が少しずつ取る。今はアプリでは使わない (保存するだけ)。
--
--   bookmeter_id            : 読書メーターの本の番号 (/books/<番号>)。見つからなければ NULL
--   bookmeter_registrations : 登録数。見つからなければ NULL
--   bookmeter_checked_at    : 最後に調べた日時。NULL の本が「未取得」、古いものから取り直す
--
-- series_cards を作り直すトリガー (trg_sync_series_cards_books) は決まった列の更新でしか動かないので、
-- この列を更新しても動かない。
--
-- 実行: SQL Editor でまるごと実行する。列を足すだけなので、すぐ終わる。
-- =====================================================================

ALTER TABLE openbd_test_books
    ADD COLUMN IF NOT EXISTS bookmeter_id            bigint,
    ADD COLUMN IF NOT EXISTS bookmeter_registrations integer,
    ADD COLUMN IF NOT EXISTS bookmeter_checked_at    timestamptz;

NOTIFY pgrst, 'reload schema';

-- 確認 (実行後に別に流す): 3列があること
-- SELECT column_name, data_type FROM information_schema.columns
--  WHERE table_name = 'openbd_test_books'
--    AND column_name IN ('bookmeter_id', 'bookmeter_registrations', 'bookmeter_checked_at');

-- ---------------------------------------------------------------------
-- 元に戻すとき (DOWN)
-- ---------------------------------------------------------------------
-- ALTER TABLE openbd_test_books
--     DROP COLUMN IF EXISTS bookmeter_id,
--     DROP COLUMN IF EXISTS bookmeter_registrations,
--     DROP COLUMN IF EXISTS bookmeter_checked_at;
