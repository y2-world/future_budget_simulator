"""
ローカル環境向けの DB バックアップ（pg_dump のカスタム形式）。

設定 DB_BACKUP_ENABLED が True のときだけ使う想定（docker-compose でのみ有効化）。
サーバーには残さず、一時ファイルに書き出してブラウザへダウンロードさせる（保存先はブラウザ側で選ぶ）。
復元例: pg_restore -U postgres -d budget_simulator --clean --if-exists <ファイル>
"""
import os
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.utils import timezone

BACKUP_FILE_PREFIX = 'future_budget_simulator_'
BACKUP_FILE_SUFFIX = '.dump'
PG_DUMP_TIMEOUT_SECONDS = 120


class DbBackupError(Exception):
    """バックアップに失敗したときの例外（メッセージは画面表示用）"""


def make_backup_filename(now=None):
    stamp = timezone.localtime(now).strftime('%Y%m%d_%H%M%S')
    return f'{BACKUP_FILE_PREFIX}{stamp}{BACKUP_FILE_SUFFIX}'


def create_db_backup(db_settings=None):
    """
    pg_dump で一時ファイルにバックアップを作成し、その Path を返す。
    呼び出し側で読み終えたら削除すること。失敗時は一時ファイルを削除して DbBackupError を送出する。
    """
    db = db_settings if db_settings is not None else settings.DATABASES['default']
    if 'postgresql' not in db.get('ENGINE', ''):
        raise DbBackupError('PostgreSQL 以外のデータベースはバックアップに対応していません。')

    fd, tmp_name = tempfile.mkstemp(prefix=BACKUP_FILE_PREFIX, suffix=BACKUP_FILE_SUFFIX)
    os.close(fd)
    tmp_path = Path(tmp_name)

    cmd = ['pg_dump', '--format=custom', '--no-password', f'--file={tmp_path}']
    if db.get('HOST'):
        cmd.append(f"--host={db['HOST']}")
    if db.get('PORT'):
        cmd.append(f"--port={db['PORT']}")
    if db.get('USER'):
        cmd.append(f"--username={db['USER']}")
    cmd.append(f"--dbname={db['NAME']}")

    # パスワードはコマンドライン（ps で見える）ではなく環境変数で渡す
    env = os.environ.copy()
    if db.get('PASSWORD'):
        env['PGPASSWORD'] = db['PASSWORD']

    try:
        completed = subprocess.run(
            cmd, env=env, capture_output=True, text=True,
            timeout=PG_DUMP_TIMEOUT_SECONDS, check=False,
        )
    except FileNotFoundError:
        tmp_path.unlink(missing_ok=True)
        raise DbBackupError('pg_dump が見つかりません。PostgreSQL クライアントをインストールしてください。')
    except subprocess.TimeoutExpired:
        tmp_path.unlink(missing_ok=True)
        raise DbBackupError(f'バックアップが {PG_DUMP_TIMEOUT_SECONDS} 秒以内に終わりませんでした。')

    if completed.returncode != 0:
        tmp_path.unlink(missing_ok=True)
        detail = (completed.stderr or '').strip().splitlines()
        raise DbBackupError('pg_dump が失敗しました: ' + (detail[-1] if detail else f'終了コード {completed.returncode}'))

    if tmp_path.stat().st_size == 0:
        tmp_path.unlink(missing_ok=True)
        raise DbBackupError('バックアップファイルが空でした。')

    return tmp_path
