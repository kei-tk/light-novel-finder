"""
版元ドットコムに書影が無いレーベルの書影を、出版社の公式サイトから取って Storage に置く (毎週金曜のタスク)。

GCノベルズ・GCN文庫 (マイクロマガジン社) は、版元ドットコムの書影の URL が 404 になる。
公式サイト gcnovels.jp を ISBN で検索すると本のページが見つかり、og:image に書影がある。
その画像は 1冊 1〜2MB あり、アプリは画像を縮めずに出すので、幅 600px の JPEG に縮めて
Storage のバケット covers (migration 044) に <ISBN>.jpg で置き、cover_image_url をその URL にする。

対象: 下の LABELS の本のうち、cover_image_url がまだ Storage の URL でないものと、
発売日が今日の前後30日のもの (予約中の仮の画像が、あとから本物に替わるため取り直す)。
公式サイトで見つからない本 (予約中でまだページが無いなど) は、そのままにして次の週にもう一度探す。

使い方:
  python -m scripts.fetch_publisher_covers --dry-run           # 見つかるかだけ確かめる (DB・Storage は変えない)
  python -m scripts.fetch_publisher_covers                     # 置いて DB を更新する
  python -m scripts.fetch_publisher_covers --limit 20          # 最初の 20冊だけ
"""
import sys
import os
import io
import re
import time
import argparse
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
from PIL import Image

from app.config import settings
from app.services.supabase_client import get_supabase
from app.services.pipeline_common import paginate, window

LABELS = ["GC NOVELS", "GCN文庫"]
SEARCH_URL = "https://gcnovels.jp/search"
BUCKET = "covers"
WIDTH = 600       # 版元ドットコムの書影 (_600) と同じ幅
QUALITY = 82      # 600px でおよそ 60〜120KB
INTERVAL = 1.0    # 公式サイトへの間隔 (秒)。1冊につき 3回 (検索・本のページ・画像) 読む

_BOOK_LINK = re.compile(r"https://gcnovels\.jp/book/(\d+)")
_OG_IMAGE = re.compile(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"')


def public_prefix() -> str:
    return f"{settings.supabase_url.rstrip('/')}/storage/v1/object/public/{BUCKET}/"


def find_cover(client: httpx.Client, isbn: str) -> str | None:
    """公式サイトで ISBN を検索し、本のページの og:image を返す。見つからなければ None"""
    r = client.get(SEARCH_URL, params={"isbn": isbn})
    r.raise_for_status()
    ids = sorted(set(_BOOK_LINK.findall(r.text)))
    # 検索結果が1冊に絞れないときは、取り違えを避けて使わない
    if len(ids) != 1:
        return None
    time.sleep(INTERVAL)
    page = client.get(f"https://gcnovels.jp/book/{ids[0]}")
    page.raise_for_status()
    # 検索の取り違えに備え、本のページにその ISBN が書かれていることを確かめる
    if isbn not in page.text:
        return None
    m = _OG_IMAGE.search(page.text)
    return m.group(1) if m else None


def shrink(data: bytes) -> bytes:
    img = Image.open(io.BytesIO(data))
    img = img.convert("RGB")
    if img.width > WIDTH:
        img = img.resize((WIDTH, round(img.height * WIDTH / img.width)), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=QUALITY, optimize=True, progressive=True)
    return out.getvalue()


def main(args) -> None:
    supabase = get_supabase()
    prefix = public_prefix()
    if not args.dry_run:
        # 1冊ずつ失敗させて公式サイトを読み続けないよう、最初に止める
        # (get_bucket は storage3 の不具合で、あるバケットでも例外になるので一覧で確かめる)
        if BUCKET not in {b.name for b in supabase.storage.list_buckets()}:
            print(f"[停止] Storage にバケット {BUCKET} が無い (migration 044 が未適用)")
            return
    lo, hi = window(args.days)
    books = paginate(lambda: supabase.table("openbd_test_books").select("isbn,title,cover_image_url,published_date")
                     .in_("imprint", LABELS).order("isbn"))
    targets = [b for b in books if not (b.get("cover_image_url") or "").startswith(prefix)
               or lo <= (b.get("published_date") or "") <= hi]
    print(f"[対象] {', '.join(LABELS)} {len(books)}冊のうち、自前の書影が無いか発売日が {lo}〜{hi} の {len(targets)}冊"
          + (f" (今回は {args.limit}冊まで)" if args.limit else ""))
    if args.limit:
        targets = targets[:args.limit]

    done = missing = failed = 0
    with httpx.Client(timeout=30, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 (RanobeFinder cover fetch)"}) as client:
        for n, b in enumerate(targets, 1):
            isbn = b["isbn"]
            try:
                src = find_cover(client, isbn)
                time.sleep(INTERVAL)
                if not src:
                    missing += 1
                    print(f"  - {isbn} 公式サイトに見つからない {b['title'][:40]}")
                    continue
                if args.dry_run:
                    done += 1
                    print(f"  + {isbn} {src}")
                    continue
                img = client.get(src)
                img.raise_for_status()
                time.sleep(INTERVAL)
                body = shrink(img.content)
                supabase.storage.from_(BUCKET).upload(
                    f"{isbn}.jpg", body, {"content-type": "image/jpeg", "upsert": "true", "cache-control": "604800"})
                supabase.table("openbd_test_books").update({"cover_image_url": f"{prefix}{isbn}.jpg"}).eq("isbn", isbn).execute()
                done += 1
                print(f"  + {isbn} {len(img.content) // 1024}KB → {len(body) // 1024}KB")
            except Exception as e:  # 1冊の失敗で止めず、次の週にもう一度取る
                failed += 1
                print(f"  ! {isbn} {type(e).__name__}: {e}")
            if n % 50 == 0:
                print(f"  … {n}/{len(targets)}")

    print(f"[結果] 置いた {done} / 見つからない {missing} / 失敗 {failed}" + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="出版社の公式サイトから書影を取って Storage に置く")
    parser.add_argument("--dry-run", action="store_true", help="見つかるかだけ確かめる")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--days", type=int, default=30, help="発売日が前後この日数の本は、書影があっても取り直す")
    main(parser.parse_args())
