import sys
p = r"frontend\src\pages\PaperTrading.jsx"
with open(p, encoding="utf-8") as f:
    src = f.read()

old = """  const handleDelete = async (accountId) => {
    if (!window.confirm(`Delete account ${accountId}? This cannot be undone.`)) return;
    try { await axios.delete(`${API}/accounts/${accountId}`); fetchAll(); }
    catch { setError("Delete failed"); }
  };"""

new = """  const handleDelete = async (accountId) => {
    if (!window.confirm(`Delete account ${accountId}? This cannot be undone.`)) return;
    try {
      const res = await axios.delete(`${API}/accounts/${accountId}`);
      toast.success(res.data?.message || `Account ${accountId} deleted`);
      fetchAll();
    } catch (e) {
      const msg = e.response?.data?.detail || e.response?.data?.message || "Delete failed";
      toast.error(msg);
      console.error("Delete account error:", e.response?.data || e);
    }
  };"""

if old not in src:
    print("ERROR: pattern not found!")
    sys.exit(1)
with open(p, "w", encoding="utf-8") as f:
    f.write(src.replace(old, new, 1))
print("OK: handleDelete updated")
