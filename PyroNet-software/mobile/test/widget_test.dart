import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:watchtower/store.dart';

/// The phone applies the node's messages the way the web dashboard does.
void main() {
  test('snapshot, upsert, remove and set build the same view as the node', () async {
    SharedPreferences.setMockInitialValues({});
    final st = Store(await SharedPreferences.getInstance());
    st.handle({'type': 'session', 'token': 'tk', 'exp': 1, 'user': {'id': 'u1', 'role': 'ranger', 'name': 'A'}});
    expect(st.canAct, isTrue);
    st.handle({'type': 'snapshot', 'state': {'alerts': [{'id': 'E1', 'status': 'pending'}], 'siren': false}});
    st.handle({'type': 'upsert', 'coll': 'alerts', 'item': {'id': 'E2', 'status': 'pending'}});
    expect(st.list('alerts').map((a) => a['id']), ['E2', 'E1']);       // a new item comes first
    st.handle({'type': 'upsert', 'coll': 'alerts', 'item': {'id': 'E1', 'status': 'confirmed'}});
    expect(st.byId('alerts', 'E1')!['status'], 'confirmed');            // a changed one stays in place
    expect(st.list('alerts').map((a) => a['id']), ['E2', 'E1']);
    st.handle({'type': 'remove', 'coll': 'alerts', 'id': 'E2'});
    expect(st.list('alerts').map((a) => a['id']), ['E1']);
    st.handle({'type': 'set', 'key': 'siren', 'value': true});
    expect(st.state!['siren'], isTrue);
    st.handle({'type': 'auth_required'});
    expect(st.session, isNull);
    expect(st.signedOut, 'expired');
  });
}
