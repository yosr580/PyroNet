"""Send radio packets or scenario steps to a running node (python node/node.py --sim).

  python node/sim.py n07          smoke at N03, high confidence (drone, escalation countdown)
  python node/sim.py weak         weak smoke at N07, no automatic escalation
  python node/sim.py burn         smoke at N04, where an accepted burn is under way
  python node/sim.py three        three confirmed fires at once (A, C, B)
  python node/sim.py sat          satellite detections (NASA FIRMS format)
  python node/sim.py silent       sensor N05 stops calling in
  python node/sim.py reset        back to the start: demo accounts and passwords, no alerts
  python node/sim.py '{"t":"event","node":"N02","score":70,"plume":60,"pm":true}'   any packet, as a sensor sends it
"""
import json, socket, sys


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    port = 8766
    out = []
    for arg in sys.argv[1:]:
        if arg.startswith('--port='):
            port = int(arg.split('=', 1)[1])
            continue
        out.append(json.loads(arg) if arg.startswith('{') else {'t': 'sim', 'step': arg})
    try:
        s = socket.create_connection(('127.0.0.1', port), timeout=5)
    except OSError:
        sys.exit('No node on 127.0.0.1:%d. Start it with: python node/node.py --sim' % port)
    f = s.makefile('rwb')
    for p in out:
        f.write((json.dumps(p) + '\n').encode())
        f.flush()
        print(p.get('step') or p.get('t'), '->', f.readline().decode().strip())
    s.close()


if __name__ == '__main__':
    main()
