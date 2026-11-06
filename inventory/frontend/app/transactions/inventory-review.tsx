import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, StyleSheet, SafeAreaView, ScrollView, TouchableOpacity, ActivityIndicator } from 'react-native';
import { useRouter } from 'expo-router';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import storage from '../../utils/storage';
import { hubClient } from '../../lib/api';
import { getThemeColors, SPACING, BORDER_RADIUS, TRANSACTION_COLORS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';
import { useMasterData } from '../../contexts/MasterDataContext';
import Card from '../../components/ui/Card';
import Button from '../../components/ui/Button';
import Input from '../../components/ui/Input';
import AppHeader from '../../components/ui/AppHeader';
import EmployeeBadge from '../../components/ui/EmployeeBadge';
import SearchablePartSelector from '../../components/SearchablePartSelector';
import RackTabs from '../../components/RackTabs';
import SuccessModal from '../../components/ui/SuccessModal';
import { showAlert } from '../../lib/alert';
import { groupByRack } from '../../utils/rackGroups';
import useAutoRefresh from '../../hooks/useAutoRefresh';

interface Draft {
    id: number;
    part: string;
    description: string;
    rack: string;
    level: string;
    bin: string;
    quantity: number;
    recording_date: string;
    saved_at: string;
}

/**
 * Review saved counts.
 *
 * Counts saved with "Save for Review" on the phone wait here. Sign in to this same app on a computer (the Hub address in the
 * browser) to look them over rack by rack, correct what is wrong, and submit. Nothing reaches Access until it is submitted.
 */
export default function InventoryReviewScreen() {
    const router = useRouter();
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);
    const { parts, ensureDataLoaded } = useMasterData();
    const [user, setUser] = useState<any>(null);
    const [items, setItems] = useState<Draft[]>([]);
    const [loading, setLoading] = useState(true);
    const [busy, setBusy] = useState(false);
    const [activeRack, setActiveRack] = useState('ALL');
    const [editingId, setEditingId] = useState<number | null>(null);
    const [edit, setEdit] = useState<{ part: string; rack: string; level: string; bin: string; quantity: string }>({ part: '', rack: '', level: '', bin: '', quantity: '' });
    const [done, setDone] = useState<{ visible: boolean; count: number }>({ visible: false, count: 0 });

    const employee = user?.name || '';
    const q = `employee=${encodeURIComponent(employee)}`;

    const load = useCallback(async (name: string) => {
        try {
            setLoading(true);
            const res = await hubClient.get(`/api/inventory/drafts?employee=${encodeURIComponent(name)}`);
            setItems(res.data.items || []);
        } catch (e: any) {
            showAlert('Could not load', e?.detail || 'The saved counts could not be loaded. Check the connection and try again.');
        } finally {
            setLoading(false);
        }
    }, []);

    // The list follows the Hub on its own (a count saved on a phone shows up here), except while a line is being edited.
    useAutoRefresh(async () => {
        if (!employee) return;
        const res = await hubClient.get(`/api/inventory/drafts?employee=${encodeURIComponent(employee)}`);
        setItems(res.data.items || []);
    }, 20000, editingId !== null || busy);

    useEffect(() => {
        (async () => {
            const raw = await storage.getItem('user');
            if (!raw) { router.replace('/auth/login' as any); return; }
            const u = JSON.parse(raw);
            setUser(u);
            ensureDataLoaded();
            load(u.name);
        })();
    }, []);

    const groups = groupByRack(items, items);
    const chips = groups.map((g) => ({ rack: g.rack, count: g.entries.length }));
    const activeGroup = groups.find((g) => g.rack === activeRack);
    const shown = activeRack === 'ALL' || !activeGroup ? groups.flatMap((g) => g.entries) : activeGroup.entries;
    const rackToSubmit = activeGroup ? activeGroup.rack : null;

    const startEdit = (d: Draft) => {
        setEditingId(d.id);
        setEdit({ part: d.part, rack: d.rack, level: d.level, bin: d.bin, quantity: String(d.quantity ?? '') });
    };

    const saveEdit = async (d: Draft) => {
        const quantity = parseFloat(edit.quantity);
        if (!edit.part || !edit.rack || !edit.level || !edit.bin || !(quantity > 0)) {
            showAlert('Check the line', 'Part, rack, level, bin and a quantity above 0 are all needed.');
            return;
        }
        setBusy(true);
        try {
            await hubClient.patch(`/api/inventory/drafts/${d.id}?${q}`, { part: edit.part, rack: edit.rack.trim(), level: edit.level.trim(), bin: edit.bin.trim(), quantity });
            setItems((prev) => prev.map((x) => (x.id === d.id ? { ...x, part: edit.part, rack: edit.rack.trim(), level: edit.level.trim(), bin: edit.bin.trim(), quantity } : x)));
            setEditingId(null);
        } catch (e: any) {
            showAlert('Not saved', e?.detail || e?.message || 'The change was not saved.');
        } finally {
            setBusy(false);
        }
    };

    const remove = (d: Draft) => {
        showAlert('Throw away this count?', `${d.part} in ${d.rack}-${d.level}-${d.bin} (qty ${d.quantity}) will not be sent.`, [
            { text: 'Keep it', style: 'cancel' },
            {
                text: 'Throw away', style: 'destructive',
                onPress: async () => {
                    try {
                        await hubClient.delete(`/api/inventory/drafts/${d.id}?${q}`);
                        setItems((prev) => prev.filter((x) => x.id !== d.id));
                    } catch (e: any) {
                        showAlert('Not removed', e?.detail || e?.message || 'The count could not be removed.');
                    }
                },
            },
        ]);
    };

    const submit = (scope: 'all' | 'rack') => {
        const n = scope === 'rack' ? (activeGroup?.entries.length ?? 0) : items.length;
        if (n === 0) return;
        showAlert(
            scope === 'rack' ? `Submit rack ${rackToSubmit}?` : `Submit all ${n} counts?`,
            `${n} count${n === 1 ? '' : 's'} will be sent to Access now. They cannot be edited here afterwards.`,
            [
                { text: 'Not yet', style: 'cancel' },
                {
                    text: 'Submit',
                    onPress: async () => {
                        setBusy(true);
                        try {
                            const res = await hubClient.post(`/api/inventory/drafts/submit?${q}`, scope === 'rack' ? { rack: rackToSubmit === 'No rack' ? '' : rackToSubmit } : {});
                            setDone({ visible: true, count: res.data.submitted });
                            if (scope === 'all') setActiveRack('ALL');
                            await load(employee);
                        } catch (e: any) {
                            showAlert('Not submitted', e?.detail || e?.message || 'The counts could not be submitted. Try again.');
                        } finally {
                            setBusy(false);
                        }
                    },
                },
            ],
        );
    };

    const row = (d: Draft) => {
        const part = parts.find((p: any) => p.cbf_part_no === d.part);
        if (editingId === d.id) {
            return (
                <View key={d.id} style={[styles.editCard, { backgroundColor: colors.card, borderColor: colors.border }]}>
                    <Text style={[styles.partNo, { color: colors.textPrimary }]}>
                        {edit.part}{(() => { const pd = parts.find((p: any) => p.cbf_part_no === edit.part); return pd ? '  ·  ' + pd.part_description : (d.description ? '  ·  ' + d.description : ''); })()}
                    </Text>
                    <SearchablePartSelector parts={parts} selectedPart={edit.part} onSelectPart={(p) => setEdit((e) => ({ ...e, part: p }))} label="Change the part (optional)" />
                    <View style={styles.row}>
                        <View style={{ flex: 1 }}><Input label="Rack" value={edit.rack} onChangeText={(v) => setEdit((e) => ({ ...e, rack: v }))} /></View>
                        <View style={{ flex: 1 }}><Input label="Level" value={edit.level} onChangeText={(v) => setEdit((e) => ({ ...e, level: v }))} /></View>
                        <View style={{ flex: 1 }}><Input label="Bin" value={edit.bin} onChangeText={(v) => setEdit((e) => ({ ...e, bin: v }))} /></View>
                    </View>
                    <Input label="Quantity" value={edit.quantity} keyboardType="numeric" onChangeText={(v) => setEdit((e) => ({ ...e, quantity: v }))} />
                    <View style={styles.row}>
                        <View style={{ flex: 1 }}><Button title="Cancel" variant="outline" onPress={() => setEditingId(null)} /></View>
                        <View style={{ flex: 1 }}><Button title="Save line" loading={busy} onPress={() => saveEdit(d)} /></View>
                    </View>
                </View>
            );
        }
        return (
            <View key={d.id} style={[styles.line, { borderBottomColor: colors.border }]}>
                <TouchableOpacity style={{ flex: 1 }} onPress={() => startEdit(d)} accessibilityLabel={`Edit ${d.part}`}>
                    <Text style={[styles.partNo, { color: colors.textPrimary }]} numberOfLines={1}>{d.part}</Text>
                    <Text style={[styles.desc, { color: colors.textSecondary }]} numberOfLines={1}>
                        {(part?.part_description || d.description || '')}{'  '}·{'  '}{d.rack}-{d.level}-{d.bin}{'  '}·{'  '}{d.recording_date}
                    </Text>
                </TouchableOpacity>
                <Text style={[styles.qty, { color: colors.textPrimary }]}>{d.quantity}</Text>
                <TouchableOpacity onPress={() => startEdit(d)} style={styles.iconBtn} accessibilityLabel="Edit">
                    <MaterialCommunityIcons name="pencil-outline" size={20} color={colors.accent} />
                </TouchableOpacity>
                <TouchableOpacity onPress={() => remove(d)} style={styles.iconBtn} accessibilityLabel="Throw away">
                    <MaterialCommunityIcons name="delete-outline" size={20} color={colors.danger} />
                </TouchableOpacity>
            </View>
        );
    };

    return (
        <View style={{ flex: 1, backgroundColor: colors.background }}>
            <SafeAreaView style={{ flex: 1 }}>
                <AppHeader showBackButton title="Review saved counts" subtitle="Check, correct, then submit" icon="clipboard-check-outline" accentColor={TRANSACTION_COLORS.inventory} />
                <ScrollView style={{ flex: 1, padding: SPACING.md }}>
                    <EmployeeBadge name={user?.name} accentColor={TRANSACTION_COLORS.inventory} />
                    <Card>
                        <Text style={[styles.note, { color: colors.textSecondary }]}>
                            These counts were saved with <Text style={{ fontWeight: '700' }}>Save for Review</Text> and have <Text style={{ fontWeight: '700' }}>not</Text> been
                            sent to Access. Look them over rack by rack, fix anything wrong, then submit. You can do this on the phone or by signing in to this app on a computer.
                        </Text>
                        {loading ? (
                            <ActivityIndicator size="large" color={colors.accent} style={{ marginVertical: SPACING.xl }} />
                        ) : items.length === 0 ? (
                            <View style={styles.empty}>
                                <MaterialCommunityIcons name="check-circle-outline" size={44} color={colors.textLight} />
                                <Text style={[styles.note, { color: colors.textSecondary, textAlign: 'center' }]}>Nothing is waiting for review.</Text>
                            </View>
                        ) : (
                            <>
                                <RackTabs racks={chips} total={items.length} active={activeGroup ? activeRack : 'ALL'} onChange={setActiveRack}>
                                    <View style={[styles.table, { borderColor: colors.border }]}>
                                        {shown.map(({ item }) => row(item))}
                                    </View>
                                </RackTabs>
                                {rackToSubmit && (
                                    <Button title={`Submit rack ${rackToSubmit} (${activeGroup!.entries.length})`} variant="secondary" disabled={busy}
                                        onPress={() => submit('rack')} style={{ marginTop: SPACING.md }} />
                                )}
                                <Button title={`Submit all ${items.length} counts`} loading={busy} onPress={() => submit('all')} style={{ marginTop: SPACING.sm }} />
                            </>
                        )}
                        <Button title="Refresh" variant="outline" disabled={busy || loading} onPress={() => load(employee)} style={{ marginTop: SPACING.sm }} />
                    </Card>
                    <View style={{ height: 40 }} />
                </ScrollView>
            </SafeAreaView>
            <SuccessModal
                visible={done.visible}
                title="Submitted"
                message="The reviewed counts were sent. They will be written to Access in a moment."
                detail={`${done.count} count${done.count === 1 ? '' : 's'} submitted`}
                color={TRANSACTION_COLORS.inventory}
                icon="clipboard-check"
                onClose={() => setDone({ visible: false, count: 0 })}
                confirmLabel="Done"
            />
        </View>
    );
}

const styles = StyleSheet.create({
    note: { fontSize: 13, lineHeight: 19, marginBottom: SPACING.md },
    empty: { alignItems: 'center', padding: SPACING.xl },
    table: { borderWidth: 1, borderRadius: BORDER_RADIUS.md, overflow: 'hidden' },
    line: { flexDirection: 'row', alignItems: 'center', paddingVertical: SPACING.md, paddingHorizontal: SPACING.md, borderBottomWidth: 1, gap: SPACING.sm },
    partNo: { fontSize: 14, fontWeight: '700' },
    desc: { fontSize: 12, marginTop: 2 },
    qty: { fontSize: 16, fontWeight: '700', minWidth: 44, textAlign: 'right' },
    iconBtn: { padding: 6 },
    editCard: { padding: SPACING.md, borderBottomWidth: 1, gap: SPACING.sm },
    row: { flexDirection: 'row', gap: SPACING.sm },
});
