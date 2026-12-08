from pathlib import Path

root = Path(__file__).resolve().parents[1]
ps = (root / "generate-api-token.ps1").read_text(encoding="utf-8-sig")

assert '$TokenName = "KSC_API_TOKEN"' in ps
assert '$SetUserEnvironment = $false' in ps
assert '$ClearUserEnvironment = $false' in ps
assert '-SetUserEnvironment' in ps
assert '-ClearUserEnvironment' in ps
assert '[Environment]::SetEnvironmentVariable($TokenName, $token, "User")' in ps
assert '默认：生成一个 KSC_API_TOKEN，仅打印，不修改持久环境。' in ps

# Current helper must not recreate the old dual-token model.
assert "'^-Name$'" not in ps
assert "'^-Role$'" not in ps
assert '-Name KSC_READ_TOKEN' not in ps
assert 'LegacyRole' not in ps
assert '生成一个 KSC_API_TOKEN' in ps

# Historical names remain only in the cleanup path.
assert '@("KSC_API_TOKEN","KSC_READ_TOKEN","KSC_ADMIN_TOKEN")' in ps
print("v0.25.7 token helper non-persistent single-token regression: OK")
