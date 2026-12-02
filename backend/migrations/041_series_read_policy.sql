-- =====================================================================
-- 041_series_read_policy.sql
-- openbd_test_series を読めるようにする RLS ポリシーを付け直し、recommend_for_me をログインユーザーだけにする。
-- どちらも ranobeNext の結合テスト (ローカルの DB に本番の構造を写したもの) で見つかった。
--
-- 1. openbd_test_series の読み取りポリシー
--    表を作り直したとき (旧表は openbd_test_series_before に改名して残っている)、011 の読み取りポリシー
--    "openbd_test_series read" が旧表に付いたまま移り、新しい表には付いていなかった。RLS は有効なので、
--    anon / authenticated からは 0 行に見える。そのため作品の詳細ページのキャッチコピー (tagline) が出ていなかった。
--    (パイプラインは service_role で読み書きするので、RLS の影響を受けていない)
--
-- 2. recommend_for_me の実行権
--    035 でログインユーザーだけに許すつもりで REVOKE ... FROM PUBLIC としたが、public スキーマの既定の権限
--    (ALTER DEFAULT PRIVILEGES) で anon にも EXECUTE が付いていた。未ログインで呼んでも auth.uid() が NULL なので
--    空が返るだけだが、035 の意図どおりに anon から外す。
--
-- 実行: SQL Editor でまるごと実行する。ポリシーと権限を変えるだけなので、すぐ終わる。
-- =====================================================================

DROP POLICY IF EXISTS "openbd_test_series read" ON openbd_test_series;
CREATE POLICY "openbd_test_series read" ON openbd_test_series FOR SELECT TO anon, authenticated USING (true);

REVOKE EXECUTE ON FUNCTION recommend_for_me(int) FROM anon;

NOTIFY pgrst, 'reload schema';

-- 確認 (実行後に別に流す):
-- (1) ポリシーが新しい表に付いていること
-- SELECT tablename, policyname FROM pg_policies WHERE tablename LIKE 'openbd_test_series%';
-- (2) anon が recommend_for_me を実行できないこと (false になる)
-- SELECT has_function_privilege('anon', 'recommend_for_me(int)', 'EXECUTE');

-- ---------------------------------------------------------------------
-- 元に戻すとき (DOWN)
-- ---------------------------------------------------------------------
-- DROP POLICY IF EXISTS "openbd_test_series read" ON openbd_test_series;
-- GRANT EXECUTE ON FUNCTION recommend_for_me(int) TO anon;
