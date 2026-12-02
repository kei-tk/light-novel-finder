-- =====================================================================
-- 042_statement_timeout.sql
-- アプリ (ranobeNext) から DB に投げた処理の時間切れ (statement_timeout) を 20秒に伸ばす。
--
-- Supabase の既定は anon (未ログイン) 3秒 / authenticated (ログイン中) 8秒。DB のキャッシュが冷えているとき
-- (再起動の直後や、しばらく使われなかったあと) に、検索の件数集計やおすすめの計算がこれを超えて
-- 57014 (canceling statement due to statement timeout) になることがある。
--
-- 対象はアプリが使う anon と authenticated だけ。パイプラインが使う service_role と、SQL Editor の postgres は変えない。
-- Data API (PostgREST) 経由の上限は 60秒なので、20秒は設定できる範囲。
-- 長く待てる分、重い処理が DB を長く占めるので、Disk IO が詰まっているときは時間切れより遅さとして表に出る。
--
-- 実行: SQL Editor でまるごと実行する。ロールの設定を変えるだけなので、すぐ終わる。
--       最後の NOTIFY で PostgREST が設定を読み直し、次のリクエストから 20秒になる
-- =====================================================================

ALTER ROLE anon SET statement_timeout = '20s';
ALTER ROLE authenticated SET statement_timeout = '20s';

NOTIFY pgrst, 'reload config';

-- 確認 (実行後に別に流す)。anon と authenticated が {statement_timeout=20s} になっていること
-- (ロールの設定は SHOW では見えないので pg_roles を見る)
-- SELECT rolname, rolconfig FROM pg_roles
-- WHERE rolname IN ('anon', 'authenticated', 'service_role', 'authenticator', 'postgres');

-- ---------------------------------------------------------------------
-- 元に戻すとき (DOWN)。Supabase の既定の値に戻す
-- ---------------------------------------------------------------------
-- ALTER ROLE anon SET statement_timeout = '3s';
-- ALTER ROLE authenticated SET statement_timeout = '8s';
-- NOTIFY pgrst, 'reload config';
