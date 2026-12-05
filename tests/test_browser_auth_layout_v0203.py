from pathlib import Path

root=Path(__file__).resolve().parents[1]
html=(root/'ui'/'index.html').read_text(encoding='utf-8')
css=(root/'ui'/'styles.css').read_text(encoding='utf-8')

assert 'class="auth-remember"' in html
assert 'class="auth-remember-copy"' in html
assert '任一已配置 Token 都是全权限，不再区分 Read / Admin' in html
assert 'class="dialog-actions auth-actions"' in html
assert '.auth-remember{display:flex!important' in css
assert '.auth-remember input[type=checkbox]' in css
assert '.auth-forget{margin-left:auto}' in css
assert '@media(max-width:620px)' in css
print('browser auth layout single-boundary compatibility: OK')