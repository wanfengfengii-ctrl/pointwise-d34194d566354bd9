import sys

from cue_service import encode
from example import Scene


def open_pair(scene):
    scene.open_shift()
    left = scene.issue('A', 'A')
    right = scene.issue('B', 'B')
    scene.deliver(left)
    return left, right


def attempt_ring(scene, order, position):
    return scene.call(order['terminal_id'], '/ring', {'order_id': order['order_id'], 'event_position': position})


def confirm_book(scene, left, right, receipt, merged):
    for cue_id in ('A', 'B'):
        status = scene.status(cue_id=cue_id)
        assert status['merge_state'] == 'established', status
        assert status['source_order_id'] == left['order_id'], status
        assert status['receipt'] == receipt, status
    assert scene.status(order=right)['sound_state'] == 'retired'
    assert scene.merged() == merged
    assert scene.ring(left, receipt['event_position']) == receipt
    assert scene.events('A') == [receipt] and scene.events('B') == []
    book = scene.close_shift()['book']
    assert book['entries'] == [{'cue_ids': ['A', 'B'], 'receipt': receipt}], book
    scene.reopen('desk')
    assert scene.book(book['book_id']) == book
    return book


def late_delivery(*, offline):
    with Scene() as scene:
        left, right = open_pair(scene)
        if offline:
            scene.lose_ring_reply(left, 1)
            scene.relays['A'].online = False
            scene.reopen('A')
            original, = scene.events('A')
        else:
            original = scene.ring(left, 1)
        merged = scene.merged()
        assert merged['merge_state'] == 'established' and merged['kept_order_id'] == left['order_id'], merged
        if offline:
            assert merged['sound_state'] == 'unresolved' and merged['receipt'] is None, merged
            scene.close_shift(status=202)
        scene.reopen('B')
        delivery = scene.deliver(right)
        code, ring = attempt_ring(scene, right, 2)
        events = {name: scene.events(name) for name in ('A', 'B')}
        if code == 200 and events == {'A': [original], 'B': [ring]} and ring['order_id'] == right['order_id']:
            print('DUPLICATE_RING ' + encode({'offline': offline, 'merge': merged, 'events': events}))
            return False
        assert delivery['state'] == 'retired', delivery
        assert (code, ring.get('error')) == (409, 'order_retired'), (code, ring)
        scene.relays['A'].online = True
        book = confirm_book(scene, left, right, original, merged)
        print(encode({'case': 'late_delivery', 'offline': offline, 'book': book}))
        return True


def lost_retirement():
    with Scene() as scene:
        left, right = open_pair(scene)
        scene.deliver(right)
        scene.relays['A'].online = False
        relay = scene.relays['B']

        def disconnect(reply):
            relay.online = False
            return reply

        relay.reply_transforms['/retire'] = disconnect
        relay.drop_next = '/retire'
        initial = scene.merged(status=202)
        assert initial['receipt'] is None, initial
        scene.reopen('B')
        evidence = scene.terminal_result(right)
        assert evidence['state'] == 'retired', evidence
        scene.reopen('desk')
        scene.relays['A'].online = True
        code, resumed = scene.call('desk', '/merge', {'request_id': 'M1', 'shift_id': 'S1',
                                                     'left_cue_id': 'A', 'right_cue_id': 'B'})
        scene.relays['A'].online = False
        ring_code, ring = attempt_ring(scene, left, 1)
        left_result = scene.terminal_result(left)
        if ring_code == 409 and left_result['state'] == 'retired' and not scene.events('A') and not scene.events('B'):
            print('LOST_LIVE_ORDER ' + encode({'first_merge': initial, 'retry': resumed, 'ring': ring,
                                               'terminal_results': [left_result, evidence]}))
            return False
        assert code == 202 and resumed['receipt'] is None, (code, resumed)
        assert ring_code == 200 and ring['order_id'] == left['order_id'], (ring_code, ring)
        scene.relays['B'].reply_transforms.clear()
        scene.relays['B'].online = True
        merged = scene.merged()
        assert merged['kept_order_id'] == left['order_id'], merged
        scene.relays['A'].online = True
        book = confirm_book(scene, left, right, ring, merged)
        print(encode({'case': 'lost_retirement', 'book': book}))
        return True


def main():
    verdicts = (late_delivery(offline=True), late_delivery(offline=False), lost_retirement())
    return 0 if all(verdicts) else 1


if __name__ == '__main__':
    sys.exit(main())
