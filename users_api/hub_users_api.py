"""
hub_users_api.py — API פנימי קטן לאימות משתמשי ה-Hub מול SQL (OUSR / OSLP / png_app_users)
רץ על peernesher-sap3, מאזין רק ל-localhost, ונחשף החוצה רק דרך Cloudflare Tunnel (hub-api.png-is.com).
ה-password_hash לא יוצא מהרשת הפנימית — האימות נעשה כאן.
"""
import os
import sys
import hmac
import base64
import hashlib
from flask import Flask, request, jsonify
from dotenv import load_dotenv

load_dotenv(r'D:\PythonProjects\.env')

# מאפשר import ל-Connections מהפרויקט המשותף
PY_LIB_PATH = os.getenv('HUB_PY_LIB_PATH', r'C:\SSIS\Prod\Python')
if PY_LIB_PATH not in sys.path:
    sys.path.append(PY_LIB_PATH)
from Connections.ConnectToSql import connect_to_db  # noqa: E402

app = Flask(__name__)

API_KEY = os.getenv('HUB_USERS_API_KEY', '')
PORT    = int(os.getenv('HUB_USERS_API_PORT', 5053))

USER_QUERY = """
select t0.USERID 'sap_userid' , t2.username 'hub_user_name' ,   t0.PortNum 'phone' , t0.E_Mail 'email' , t1.slpcode 'slp_code' ,
       t1.SlpName ,  t2.password_hash , t2.massages_hub , t2.hub_assembly
from OUSR t0 left join oslp t1 on t0.PortNum = t1.Mobil AND T1.Active = 'Y'
             left join png_app_users t2 on t2.id = t0.USERID
where t0.PortNum is not null and t0.E_Mail is not null and isnull(t2.password_hash,'') <> ''
  and t0.USERID = ?
ORDER BY t1.slpcode
"""


# ══════════════════════════════════════════════
#  אימות סיסמה — פורמט pbkdf2_sha256$iterations$salt_b64$hash_b64
# ══════════════════════════════════════════════
def verify_password(password, stored):
    try:
        algo, iterations, salt_b64, hash_b64 = stored.split('$')
    except ValueError:
        return False
    if algo != 'pbkdf2_sha256':
        return False
    expected = base64.b64decode(hash_b64)
    pw = password.encode('utf-8')
    # פורמט ראשי: salt מקודד base64 (נבדק מול הדוגמה)
    candidates = []
    try:
        candidates.append(base64.b64decode(salt_b64))
    except Exception:
        pass
    candidates.append(salt_b64.encode('utf-8'))  # תאימות לפורמט Django (salt כטקסט)
    for salt in candidates:
        dk = hashlib.pbkdf2_hmac('sha256', pw, salt, int(iterations), dklen=len(expected))
        if hmac.compare_digest(dk, expected):
            return True
    return False


def check_api_key():
    key = request.headers.get('X-Api-Key', '')
    return bool(API_KEY) and hmac.compare_digest(key, API_KEY)


@app.route('/health')
def health():
    return jsonify({'ok': True})


@app.route('/auth', methods=['POST'])
def auth():
    if not check_api_key():
        return jsonify({'error': 'forbidden'}), 403

    data       = request.get_json(silent=True) or {}
    sap_userid = str(data.get('sap_userid', '')).strip()
    password   = str(data.get('password', ''))

    if not sap_userid.isdigit() or not password:
        return jsonify({'error': 'invalid'}), 401

    conn = None
    try:
        conn   = connect_to_db()
        cursor = conn.cursor()
        cursor.execute(USER_QUERY, (int(sap_userid),))
        row  = cursor.fetchone()
        cols = [c[0] for c in cursor.description] if row else []
        cursor.close()
    except Exception as e:
        print(f'[auth] SQL error: {e}')
        return jsonify({'error': 'sql error'}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

    if not row:
        return jsonify({'error': 'invalid'}), 401

    rec = dict(zip(cols, row))
    if not verify_password(password, str(rec.get('password_hash') or '')):
        return jsonify({'error': 'invalid'}), 401

    try:
        hub_ok = int(rec.get('massages_hub') or 0) == 1
    except (TypeError, ValueError):
        hub_ok = False
    if not hub_ok:
        return jsonify({'error': 'no hub permission'}), 403

    try:
        hub_assembly = int(rec.get('hub_assembly') or 0) == 1
    except (TypeError, ValueError):
        hub_assembly = False

    slp_code = rec.get('slp_code')
    user = {
        'sap_userid'   : str(rec.get('sap_userid')),
        'hub_user_name': rec.get('hub_user_name') or '',
        'slp_code'     : str(int(slp_code)) if slp_code is not None else '',
        'slp_name'     : rec.get('SlpName') or '',
        'email'        : rec.get('email') or '',
        'hub_assembly' : hub_assembly,
    }
    print(f"[auth] OK sap_userid={user['sap_userid']} slp_code={user['slp_code']}")
    return jsonify({'ok': True, 'user': user})


if __name__ == '__main__':
    print(f'Hub Users API → http://127.0.0.1:{PORT}/health')
    app.run(host='127.0.0.1', port=PORT, debug=False)
