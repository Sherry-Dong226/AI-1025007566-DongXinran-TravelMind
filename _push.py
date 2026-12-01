import sys, os, time
sys.path.insert(0, r'..\pylibs')
from dulwich import porcelain
url = 'https://github.com/Sherry-Dong226/AI-1025007566-DongXinran-TravelMind.git'
for attempt in range(1, 5):
    try:
        r = porcelain.push('.', url, 'refs/heads/master', username='x-access-token', password=os.environ['GH_TOK'])
        print('PUSH_OK attempt', attempt, r)
        break
    except Exception as e:
        print('attempt', attempt, 'failed:', type(e).__name__, str(e)[:120])
        time.sleep(6)
else:
    print('PUSH_FAILED_ALL')
