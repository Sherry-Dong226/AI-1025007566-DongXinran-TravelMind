import sys, io
sys.path.insert(0, '.')
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
from travelmind.agent import TravelAgent
from travelmind.export import plan_from_dict, to_markdown
from travelmind import amap

a = TravelAgent()
r = a.handle('深圳2天，两个人，预算4000，喜欢摄影')
md = to_markdown(plan_from_dict(r['plan']))
for line in md.splitlines():
    if '高德' in line or '导航' in line:
        print(line[:160])
print('---')
print(amap.marker(22.5385, 113.9740, '深圳世界之窗')[:120])
print(amap.navigation(22.5385, 113.9740, '世界之窗', 22.5450, 113.9820, '欢乐谷')[:120])
print(amap.js_config())
