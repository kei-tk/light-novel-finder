-- =====================================================================
-- 044_covers_bucket.sql
-- 版元ドットコムに書影が無いレーベル (GCノベルズ・GCN文庫) の書影を、自前で置く Storage のバケット。
-- scripts/fetch_publisher_covers.py が出版社の公式サイトから取り、幅 600px に縮めて covers/<ISBN>.jpg に置く。
-- 公式サイトの画像は 1冊 1〜2MB あり、アプリは画像を縮めずに出すため、そのまま使うとページが重くなる。
--
--   public = true : アプリ (anon) は URL で読むだけ。書き込みは service role (バッチ) だけで、ポリシーは足さない
--   上限 1MB・JPEG だけ : 縮めた画像は 100KB 前後。誤って原寸の画像を置かないように
--
-- 実行: SQL Editor でまるごと実行する。
-- =====================================================================

INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES ('covers', 'covers', true, 1048576, ARRAY['image/jpeg'])
ON CONFLICT (id) DO NOTHING;

-- 確認 (実行後に別に流す): 1行出ること
-- SELECT id, public, file_size_limit, allowed_mime_types FROM storage.buckets WHERE id = 'covers';

-- ---------------------------------------------------------------------
-- 元に戻すとき (DOWN)
-- ---------------------------------------------------------------------
-- 先に中の画像を消す (Storage の画面か API で)。そのあと:
-- DELETE FROM storage.buckets WHERE id = 'covers';
-- 書影の URL も版元ドットコムのものに戻すなら、refresh_window_books を --days を広げて流す。
