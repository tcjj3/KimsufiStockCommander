from pathlib import Path

root = Path(__file__).resolve().parents[1]
ps = (root / "generate-api-token.ps1").read_text(encoding="utf-8-sig")

assert "ValidateSet" not in ps
assert '$TokenName = "KSC_API_TOKEN"' in ps
assert '$SetUserEnvironment = $false' in ps
assert '$ClearUserEnvironment = $false' in ps
assert '-SetUserEnvironment' in ps
assert '-ClearUserEnvironment' in ps
assert '[Environment]::SetEnvironmentVariable($TokenName, $token, "User")' in ps
assert '默认：生成一个 KSC_API_TOKEN，仅打印，不修改持久环境。' in ps
assert '$Role = "Both"' not in ps
assert '所有 Token 权限完全相同' in ps
print("v0.25.6 token helper non-persistent single-token regression: OK")
