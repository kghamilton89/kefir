"""Atomic destination updates and restart adoption without removing protection."""
import hashlib
import copy
import ipaddress
import json
import os
from pathlib import Path
import time

from . import linux
from .config import validate


def topology(policy):
    return copy.deepcopy({key:value for key,value in policy.items() if key not in ('sites','presets','preset_exclusions','routes')})


def fingerprint(policy):
    return hashlib.sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest()


def bindings(engine):
    children = getattr(engine,'children',None)
    if children is None:
        return [(domain,'dns') for domain in engine.selected()[0]]
    return [(domain,f't{child.slot}dns') for child in children for domain in child.selected()[0]]


def domain_set(domain,family):
    return 'h'+hashlib.sha256(domain.encode()).hexdigest()[:32]+str(family)


def declarations(engine):
    return '\n '.join(f'set {domain_set(domain,family)} {{ type ipv{family}_addr; }}'
                      for domain,_ in bindings(engine) for family in (4,6))


def ownership(engine):
    result=linux.command(['nft','-j','list','table','inet',linux.NFT])
    objects=json.loads(result.stdout)['nftables']
    owner='owner_'+engine.token.removeprefix('kefir-')
    if not any(item.get('chain',{}).get('name')==owner for item in objects):
        raise ValueError('Firewall ownership changed; refusing to replace rules')
    return objects


def replacement(engine, objects):
    saved={item['set']['name']:item['set'].get('elem',[]) for item in objects if 'set' in item}
    script=f'delete table inet {linux.NFT}\n'+engine.nft_config()
    aggregate={}
    for domain,prefix in bindings(engine):
        for family in (4,6):
            name=domain_set(domain,family)
            values=set()
            for entry in saved.get(name,[]):
                address=ipaddress.ip_address(entry)
                if address.version != family:
                    raise ValueError('Unexpected DNS set address family')
                values.add(str(address))
            if values:
                script+=f'add element inet {linux.NFT} {name} {{ '+', '.join(sorted(values))+' }\n'
                aggregate.setdefault(prefix+str(family),set()).update(values)
    for name,values in aggregate.items():
        script+=f'add element inet {linux.NFT} {name} {{ '+', '.join(sorted(values))+' }\n'
    return script


def create(policy,directory,options):
    if 'tunnels' in policy:
        from .linux_multi import MultiEngine
        return MultiEngine(policy,directory,options)
    return linux.Engine(policy,directory,options)


def children(engine):
    return getattr(engine,'children',[engine])


def stop_dns(engine):
    if engine.dns and engine.dns.poll() is None:
        engine.dns.terminate()
        try:
            engine.dns.wait(timeout=5)
        except linux.subprocess.TimeoutExpired:
            engine.dns.kill()
            engine.dns.wait(timeout=5)
    if engine.dns_log:
        engine.dns_log.close()
    engine.dns=engine.dns_log=None


def start_dns(engine):
    engine.dns_log=(engine.directory/'dnsmasq.log').open('a')
    engine.dns=linux.subprocess.Popen([linux.executable('dnsmasq'),'--keep-in-foreground',
                                     f'--conf-file={engine.directory / "dnsmasq.conf"}'],
                                     stdout=engine.dns_log,stderr=engine.dns_log,env=linux.environment())
    time.sleep(.2)
    if engine.dns.poll() is not None:
        raise RuntimeError('DNS helper failed to start')


def reload_policy(engine,policy):
    policy=validate(policy)
    if topology(policy)!=topology(engine.policy):
        raise ValueError('Tunnel/setup changes need service reinstallation; only destination edits apply live')
    if policy==engine.policy:
        return engine
    candidate=create(policy,engine.directory,engine.options)
    candidate.token=engine.token
    candidate.local4, candidate.local6=engine.local4,engine.local6
    for previous,new in zip(children(engine),children(candidate)):
        new.wg,new.original_mark=previous.wg,previous.original_mark
        new.local4,new.local6=previous.local4,previous.local6
        new.address_families=previous.address_families
    previous_dns=(engine.directory/'dnsmasq.conf').read_text()
    pending=engine.directory/'dnsmasq.next'
    pending.write_text(candidate.dns_config())
    linux.command(['dnsmasq','--test',f'--conf-file={pending}'])
    stop_dns(engine)  # Freeze learned sets before taking their snapshot.
    committed=False
    try:
        objects=ownership(engine)
        script=replacement(candidate,objects)
        linux.command(['nft','--check','-f','-'],text=script)
        candidate.journal()  # Durable new intent before the atomic firewall change.
        linux.command(['nft','-f','-'],text=script)
        committed=True
        pending.replace(engine.directory/'dnsmasq.conf')
        start_dns(candidate)
        candidate.active=True
        candidate.journal()
        candidate.lock,engine.lock=engine.lock,None
        engine.active=False
        return candidate
    except BaseException:
        stop_dns(candidate)
        if committed:
            # Restore old intent with learned addresses, also as one transaction.
            ownership(engine)
            linux.command(['nft','-f','-'],text=replacement(engine,objects))
        (engine.directory/'dnsmasq.conf').write_text(previous_dns)
        start_dns(engine)
        engine.journal()
        raise
    finally:
        pending.unlink(missing_ok=True)


def resume(directory,expected_topology):
    directory=Path(directory)
    if directory.is_symlink() or directory.stat().st_uid!=0 or directory.stat().st_mode & 0o022:
        raise ValueError('Untrusted runtime directory')
    lock=linux.namespace_lock()
    engine=None
    try:
        state=json.loads((directory/'journal.json').read_text())
        if state.get('live_schema')!=1:
            raise ValueError('Older runtime journal needs explicit kefir recover before service startup')
        policy=validate(state['policy'])
        if topology(policy)!=expected_topology:
            raise ValueError('Runtime journal belongs to another service topology')
        try:
            if Path(f"/proc/{state['pid']}/stat").read_text().split()[21]==state['start']:
                raise ValueError('Previous runner is still alive')
        except FileNotFoundError:
            pass
        engine=create(policy,directory,linux.Options(**state['options']))
        entries=state.get('tunnels',[state])
        if len(entries)!=len(children(engine)):
            raise ValueError('Runtime journal tunnel count does not match policy')
        engine.token=state['token']
        for child,item in zip(children(engine),entries):
            linux.validate_cleanup(dict(item,token=state['token']))
            if item['interface']!=child.interface or item['wg'] not in ('wg','awg'):
                raise ValueError('Runtime journal interface does not match policy')
            if type(item.get('original_mark')) is not int:
                raise ValueError('Missing original tunnel mark in runtime journal')
            child.wg,child.original_mark=item['wg'],item['original_mark']
        engine.local4=[str(ipaddress.IPv4Network(x)) for x in state['local4']]
        engine.local6=[str(ipaddress.IPv6Network(x)) for x in state['local6']]
        # Stop only a leftover resolver for this exact root-owned config. systemd
        # normally already removed it via KillMode=control-group.
        linux.stop_resolvers(directory)
        objects=ownership(engine)
        linux.command(['nft','-f','-'],text=replacement(engine,objects))
        (directory/'dnsmasq.conf').write_text(engine.dns_config())
        start_dns(engine)
        engine.active=True
        engine.lock=lock
        engine.reconcile()
        engine.journal()
        return engine
    except BaseException:
        if engine:
            stop_dns(engine)
            engine.lock=None
        os.close(lock)
        raise  # Preserve the firewall and journal on failed adoption.
