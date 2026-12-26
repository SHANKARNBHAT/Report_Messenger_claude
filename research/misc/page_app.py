import sys, runpy, json, subprocess, re; sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import requests
REPO = r"C:\Users\shank\Report_Messenger_claude"
real_get = requests.get
def git(*a): return subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True, encoding="utf-8").stdout
class Fake:
    def __init__(self, body, code=200): self.text, self.status_code = body, code
    ok = property(lambda self: self.status_code < 400)
    reason = "fake"
    def json(self): return json.loads(self.text)
    def raise_for_status(self):
        if self.status_code >= 400: raise requests.HTTPError(str(self.status_code))
def fake_get(url, *a, **k):
    m = re.search(r"/contents/([^?]*)\?ref=auto-trader-data", url)
    if m:
        path = m.group(1).rstrip("/")
        names = git("ls-tree", "--name-only", "FETCH_HEAD", path + "/").split()
        if names and names != [path]:
            return Fake(json.dumps([{"path": n, "name": n.split("/")[-1], "sha": n} for n in names]))
        body = git("show", f"FETCH_HEAD:{path}")
        return Fake(body) if body else Fake('{"message":"Not Found"}', 404)
    return real_get(url, *a, **k)
requests.get = fake_get
requests.post = lambda *a, **k: Fake("{}", 403)  # never dispatch a real run
requests.post = lambda *a, **k: Fake("{}", 403)
import os
runpy.run_path(REPO + "\\" + os.environ["PAGE"], run_name="__main__")
