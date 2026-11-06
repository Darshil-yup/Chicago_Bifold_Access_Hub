import React, { useState, useEffect, useRef } from 'react';
import {
    View,
    Text,
    StyleSheet,
    SafeAreaView,
    ScrollView,
    TouchableOpacity,
    ActivityIndicator,
    Platform,
} from 'react-native';
import { useRouter } from 'expo-router';
import storage from '../../utils/storage';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import DateTimePicker from '@react-native-community/datetimepicker';
import { hubClient } from '../../lib/api';
import { useOutbox } from '../../contexts/OutboxContext';
import SearchablePartSelector from '../../components/SearchablePartSelector';
import PartThumb from '../../components/ui/PartThumb';
import SearchableProjectSelector from '../../components/SearchableProjectSelector';
import { getThemeColors, COLORS, SPACING, BORDER_RADIUS, TRANSACTION_COLORS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';
import Card from '../../components/ui/Card';
import Button from '../../components/ui/Button';
import Input from '../../components/ui/Input';
import AppHeader from '../../components/ui/AppHeader';
import EmployeeBadge from '../../components/ui/EmployeeBadge';
import InventoryDateViewer from '../../components/InventoryDateViewer';
import QRScanner from '../../components/QRScanner';
import { useMasterData } from '../../contexts/MasterDataContext';
import SuccessModal from '../../components/ui/SuccessModal';
import { showAlert } from '../../lib/alert';

interface Part {
    cbf_part_no: string;
    vendor_part_no: string;
    finish: string;
    part_description: string;
}

interface InventoryEntry {
    cbf_part_number: string;
    rack: string;
    level: string;
    bin: string;
    quantity: number;
}

export default function InventoryScreen() {
    const router = useRouter();
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);
    const { parts, ensureDataLoaded, loading: masterLoading } = useMasterData();
    const { enqueue } = useOutbox();
    const [user, setUser] = useState<any>(null);
    const [recordingDate, setRecordingDate] = useState(new Date());
    const [showDatePicker, setShowDatePicker] = useState(false);

    // Date viewer states
    const [availableDates, setAvailableDates] = useState<string[]>([]);
    const [selectedViewDate, setSelectedViewDate] = useState<string>('');
    const [showDateDropdown, setShowDateDropdown] = useState(false);

    const [entries, setEntries] = useState<InventoryEntry[]>([
        { cbf_part_number: '', rack: '', level: '', bin: '', quantity: 0 },
    ]);
    const [loading, setLoading] = useState(false);
    const [loadingData, setLoadingData] = useState(true);
    const [locationScannerVisible, setLocationScannerVisible] = useState(false);
    const [locationScanEntryIndex, setLocationScanEntryIndex] = useState<number | null>(null);
    // Ref ensures the latest index is always available inside the scan callback (no stale closure)
    const locationScanEntryIndexRef = useRef<number | null>(null);
    const [editingRowIndex, setEditingRowIndex] = useState<number | null>(null);
    const [entrySearchQuery, setEntrySearchQuery] = useState('');
    const [successModal, setSuccessModal] = useState<{ visible: boolean; count: number; held?: boolean }>({ visible: false, count: 0 });
    // Counts saved for review (not sent to Access yet): reviewed and submitted on the Review screen, here or on a computer.
    const [draftCount, setDraftCount] = useState(0);
    // A part's location is filled in from where it was last counted: the cache avoids asking the Hub twice, the ref gives async code the current list.
    const lastLocationCache = useRef<Record<string, { rack: string; level: string; bin: string } | null>>({});
    const entriesRef = useRef<InventoryEntry[]>([]);
    const [autoFilled, setAutoFilled] = useState<Record<number, boolean>>({});
    // With hundreds of counted lines the list scrolls inside its own box: a new entry must scroll into view by itself.
    const tableScrollRef = useRef<ScrollView>(null);

    entriesRef.current = entries;

    useEffect(() => {
        loadUserAndData();
    }, []);

    const loadUserAndData = async () => {
        try {
            const userData = await storage.getItem('user');
            if (!userData) {
                router.replace('/auth/login' as any);
                return;
            }
            const parsedUser = JSON.parse(userData);
            setUser(parsedUser);

            // Parts come from shared context (no extra network call if already cached)
            await Promise.all([
                ensureDataLoaded(),
                hubClient.get('/api/inventory/dates').catch(() => ({ data: [] }))
                    .then(res => setAvailableDates(res.data)),
                hubClient.get(`/api/inventory/drafts?employee=${encodeURIComponent(parsedUser.name || '')}`).catch(() => ({ data: { count: 0 } }))
                    .then(res => setDraftCount(res.data?.count ?? 0)),
            ]);
            setLoadingData(false);
        } catch (error) {
            console.error('Error loading data:', error);
            showAlert('Error', 'Failed to load data');
            setLoadingData(false);
        }
    };

    const addEntry = () => {
        setEntries([...entries, { cbf_part_number: '', rack: '', level: '', bin: '', quantity: 0 }]);
        setTimeout(() => tableScrollRef.current?.scrollToEnd({ animated: true }), 150);
    };

    const removeEntry = (index: number) => {
        showAlert(
            'Remove Entry',
            'Are you sure you want to remove this entry?',
            [
                { text: 'Cancel', style: 'cancel' },
                {
                    text: 'Remove',
                    style: 'destructive',
                    onPress: () => {
                        const newEntries = entries.filter((_, i) => i !== index);
                        setEntries(newEntries);
                        setEditingRowIndex(null);
                    },
                },
            ]
        );
    };

    const updateEntry = (index: number, field: keyof InventoryEntry, value: any) => {
        const newEntries = [...entries];
        newEntries[index] = { ...newEntries[index], [field]: value };
        setEntries(newEntries);
        if (field === 'rack' || field === 'level' || field === 'bin') {
            setAutoFilled((m) => (m[index] ? { ...m, [index]: false } : m));
        }
    };

    // A part picked for a line gets the location of its LAST count: the latest line of this list with that part, else the last count the
    // Hub has in Access. Only an empty location is filled; anything already typed or scanned is never overwritten.
    const fillLocationFor = async (index: number, partNo: string) => {
        if (!partNo) return;
        const hasLocation = (e: InventoryEntry) => !!(e.rack && e.level && e.bin);
        const stillEmpty = () => {
            const e = entriesRef.current[index];
            return !!e && e.cbf_part_number === partNo && !e.rack && !e.level && !e.bin;
        };
        const apply = (loc: { rack: string; level: string; bin: string }) => {
            if (!stillEmpty()) return;
            updateEntryFields(index, { rack: loc.rack, level: loc.level, bin: loc.bin });
            setAutoFilled((m) => ({ ...m, [index]: true }));
        };
        const here = [...entriesRef.current].reverse().find((e, i) => {
            const originalIndex = entriesRef.current.length - 1 - i;
            return originalIndex !== index && e.cbf_part_number === partNo && hasLocation(e);
        });
        if (here) {
            apply({ rack: here.rack, level: here.level, bin: here.bin });
            return;
        }
        if (partNo in lastLocationCache.current) {
            const cached = lastLocationCache.current[partNo];
            if (cached) apply(cached);
            return;
        }
        try {
            const res = await hubClient.get(`/api/inventory/last-location?part=${encodeURIComponent(partNo)}`);
            const loc = res.data?.found ? { rack: String(res.data.rack || ''), level: String(res.data.level || ''), bin: String(res.data.bin || '') } : null;
            lastLocationCache.current[partNo] = loc && loc.rack && loc.level && loc.bin ? loc : null;
            if (lastLocationCache.current[partNo]) apply(lastLocationCache.current[partNo] as { rack: string; level: string; bin: string });
        } catch {
            // No connection or no record: the worker enters the location as before.
        }
    };

    const selectPart = (index: number, partNo: string) => {
        updateEntryFields(index, { cbf_part_number: partNo });
        void fillLocationFor(index, partNo);
    };

    // Update multiple fields at once (avoids stale closure when setting rack+level+bin together)
    const updateEntryFields = (index: number, fields: Partial<InventoryEntry>) => {
        setEntries(prev => {
            const newEntries = [...prev];
            newEntries[index] = { ...newEntries[index], ...fields };
            return newEntries;
        });
    };

    const formatDate = (date: Date) => {
        return date.toLocaleDateString('en-GB'); // DD/MM/YYYY
    };

    const onDateChange = (event: any, selectedDate?: Date) => {
        setShowDatePicker(false);
        if (selectedDate) {
            setRecordingDate(selectedDate);
        }
    };

    // hold = true: keep the lines as drafts to look over first (the Review screen submits them); false: send them now.
    const handleSubmit = async (hold: boolean = false) => {
        const validEntries = entries.filter(
            (e) => e.cbf_part_number && e.rack && e.level && e.bin && e.quantity > 0
        );

        if (validEntries.length === 0) {
            showAlert('Error', 'Please add at least one complete entry (Part, Location, Qty > 0)');
            return;
        }

        setLoading(true);

        try {
            // One queued item per counted line; each gets its own stable id.
            await Promise.all(
                validEntries.map((entry) =>
                    enqueue({
                        transaction_type: 'inventory',
                        hold,
                        employee_name: user.name,
                        payload: {
                            part: entry.cbf_part_number,
                            employee: user.name,
                            quantity: entry.quantity,
                            rack: entry.rack,
                            level: entry.level,
                            bin: entry.bin,
                            recording_date: formatDate(recordingDate),
                        },
                    })
                )
            );

            if (hold) setDraftCount((n) => n + validEntries.length);
            setSuccessModal({ visible: true, count: validEntries.length, held: hold });
        } catch (error: any) {
            console.error('Error queueing inventory:', error);
            showAlert('Error', 'Could not save inventory to the device queue.');
        } finally {
            setLoading(false);
        }
    };

    if (loadingData) {
        return (
            <View style={styles.loadingContainer}>
                <ActivityIndicator size="large" color={colors.accent} />
            </View>
        );
    }

    return (
        <View style={{ flex: 1, backgroundColor: colors.background }}>
            <SafeAreaView style={styles.container}>
                <AppHeader
                    showBackButton
                    title="Inventory"
                    subtitle="Physical count"
                    icon="clipboard-list"
                    accentColor={TRANSACTION_COLORS.inventory}
                />

                <ScrollView style={styles.content}>
                    <SuccessModal
                        visible={successModal.visible}
                        title={successModal.held ? 'Saved for review' : 'Inventory Saved!'}
                        message={successModal.held
                            ? 'Your counts are saved and NOT sent yet. Open Review saved counts here, or sign in to this app on a computer, check them and submit.'
                            : 'Physical count has been recorded successfully.'}
                        detail={successModal.held ? `${successModal.count} item(s) waiting for review` : `${successModal.count} item(s) logged`}
                        color={TRANSACTION_COLORS.inventory}
                        icon="clipboard-check"
                        onClose={() => { setSuccessModal({ visible: false, count: 0 }); router.back(); }}
                        confirmLabel="Done"
                    />
                    <EmployeeBadge name={user?.name} accentColor={TRANSACTION_COLORS.inventory} />

                    {/* View Past Inventory Section */}
                    <Card style={styles.viewSection}>
                        <View style={styles.sectionHeader}>
                            <MaterialCommunityIcons name="history" size={20} color={colors.accent} />
                            <Text style={[styles.sectionTitle, { color: colors.textPrimary }]}>
                                View Past Inventory
                            </Text>
                        </View>

                        {/* New Entry button — always visible */}
                            <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: SPACING.xs }}>
                                <Text style={[styles.label, { color: colors.textSecondary, marginBottom: 0 }]}>
                                    {availableDates.length === 0 ? 'No past records yet' : 'Select Date'}
                                </Text>
                                {!!selectedViewDate && (
                                    <TouchableOpacity
                                        style={{ flexDirection: 'row', alignItems: 'center', gap: 4, backgroundColor: colors.accent, paddingHorizontal: 8, paddingVertical: 4, borderRadius: BORDER_RADIUS.sm }}
                                        onPress={() => { setSelectedViewDate(''); setShowDateDropdown(false); setShowDatePicker(false); }}
                                    >
                                        <MaterialCommunityIcons name="undo-variant" size={16} color={colors.primary} />
                                        <Text style={{ fontSize: 12, fontWeight: '700', color: colors.primary }}>New Entry</Text>
                                    </TouchableOpacity>
                                )}
                            </View>

                            {availableDates.length > 0 && (
                                <>
                                    <TouchableOpacity
                                        style={[styles.dateDropdown, { borderColor: colors.border }]}
                                        onPress={() => setShowDateDropdown(!showDateDropdown)}
                                    >
                                        <Text style={[styles.dateDropdownText, { color: selectedViewDate ? colors.textPrimary : colors.textLight }]}>
                                            {selectedViewDate || 'Select a date to view past records...'}
                                        </Text>
                                        <MaterialCommunityIcons
                                            name={showDateDropdown ? "chevron-up" : "chevron-down"}
                                            size={24}
                                            color={colors.textSecondary}
                                        />
                                    </TouchableOpacity>

                                    {showDateDropdown && (
                                        <ScrollView
                                            style={[styles.dateList, { backgroundColor: colors.card, borderColor: colors.border }]}
                                            nestedScrollEnabled={true}
                                            keyboardShouldPersistTaps="handled"
                                        >
                                            {availableDates.map((date, index) => (
                                                <TouchableOpacity
                                                    key={index}
                                                    style={[
                                                        styles.dateItem,
                                                        selectedViewDate === date && styles.dateItemSelected,
                                                        selectedViewDate === date && { backgroundColor: colors.primaryLight }
                                                    ]}
                                                    onPress={() => {
                                                        setSelectedViewDate(date);
                                                        setShowDateDropdown(false);
                                                    }}
                                                >
                                                    <MaterialCommunityIcons
                                                        name="calendar-check"
                                                        size={16}
                                                        color={selectedViewDate === date ? colors.primary : colors.textSecondary}
                                                    />
                                                    <Text style={[
                                                        styles.dateItemText,
                                                        { color: selectedViewDate === date ? colors.primary : colors.textPrimary }
                                                    ]}>
                                                        {date}
                                                    </Text>
                                                </TouchableOpacity>
                                            ))}
                                        </ScrollView>
                                    )}
                                </>
                            )}
                    </Card>

                    {showDatePicker && (
                        <DateTimePicker
                            value={recordingDate}
                            mode="date"
                            display={Platform.OS === 'ios' ? 'spinner' : 'default'}
                            onChange={onDateChange}
                        />
                    )}

                    {/* InventoryDateViewer Component */}
                    {selectedViewDate && !showDatePicker && (
                        <InventoryDateViewer
                            selectedDate={selectedViewDate}
                            parts={parts}
                            employeeName={user?.name}
                        />
                    )}

                    {/* Add New Inventory Mode (Active when no historical date is selected) */}
                    {!selectedViewDate && !showDatePicker && (
                        <Card>
                            {/* Search bar */}
                            <View style={[styles.searchContainer]}>
                                <Input
                                    placeholder="Search by Part No. or Description..."
                                    value={entrySearchQuery}
                                    onChangeText={setEntrySearchQuery}
                                    leftElement={<MaterialCommunityIcons name="magnify" size={20} color={colors.textSecondary} style={{ paddingLeft: SPACING.sm, paddingRight: SPACING.xs }} />}
                                    rightElement={
                                        entrySearchQuery.length > 0 ? (
                                            <TouchableOpacity onPress={() => setEntrySearchQuery('')} style={{ padding: SPACING.sm }}>
                                                <MaterialCommunityIcons name="close-circle" size={20} color={colors.textLight} />
                                            </TouchableOpacity>
                                        ) : undefined
                                    }
                                />
                            </View>

                            {/* Sticky-header table */}
                            <ScrollView
                                ref={tableScrollRef}
                                style={[styles.tableScrollView, { borderColor: colors.border }]}
                                stickyHeaderIndices={[0]}
                                showsVerticalScrollIndicator={false}
                                nestedScrollEnabled={true}
                            >
                                {/* Header row */}
                                <View style={[styles.tableHeader, { backgroundColor: colors.background, borderBottomColor: colors.border }]}>
                                    <Text style={[styles.tableHeaderText, { flex: 2, color: colors.textSecondary }]}>CBF Part No.</Text>
                                    <Text style={[styles.tableHeaderText, { flex: 1, textAlign: 'center', color: colors.textSecondary }]}>Rack</Text>
                                    <Text style={[styles.tableHeaderText, { flex: 1, textAlign: 'center', color: colors.textSecondary }]}>Level</Text>
                                    <Text style={[styles.tableHeaderText, { flex: 1, textAlign: 'center', color: colors.textSecondary }]}>Bin</Text>
                                    <Text style={[styles.tableHeaderText, { flex: 1, textAlign: 'right', color: colors.textSecondary }]}>Qty</Text>
                                </View>

                                <View>
                                    {entries.length === 0 ? (
                                        <View style={styles.emptyState}>
                                            <MaterialCommunityIcons name="clipboard-off-outline" size={40} color={colors.textLight} />
                                            <Text style={[styles.emptyStateText, { color: colors.textSecondary }]}>No entries yet</Text>
                                            <Text style={[styles.emptyStateSubText, { color: colors.textLight }]}>{'Tap "Add Another Entry" to begin'}</Text>
                                        </View>
                                    ) : entries
                                        .map((entry, index) => ({ entry, originalIndex: index }))
                                        .filter(({ entry }) => {
                                            if (!entrySearchQuery) return true;
                                            const partDetails = parts.find(p => p.cbf_part_no === entry.cbf_part_number);
                                            const q = entrySearchQuery.toLowerCase();
                                            return (
                                                entry.cbf_part_number.toLowerCase().includes(q) ||
                                                (partDetails?.part_description?.toLowerCase() || '').includes(q)
                                            );
                                        })
                                        .map(({ entry, originalIndex }) => {
                                            const isEditing = editingRowIndex === originalIndex;
                                            const partDetails = parts.find(p => p.cbf_part_no === entry.cbf_part_number);

                                            if (isEditing) {
                                                return (
                                                    <View key={originalIndex} style={[styles.editCard, { backgroundColor: colors.card }]}>
                                                        <View style={styles.entryHeader}>
                                                            <TouchableOpacity
                                                                style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}
                                                                onPress={() => setEditingRowIndex(null)}
                                                            >
                                                                <MaterialCommunityIcons name="chevron-up" size={24} color={colors.textSecondary} />
                                                                <Text style={[styles.entryTitle, { color: colors.textSecondary, fontSize: 14 }]}>
                                                                    Editing Entry #{originalIndex + 1}
                                                                </Text>
                                                            </TouchableOpacity>
                                                            {entries.length > 1 && (
                                                                <TouchableOpacity onPress={() => removeEntry(originalIndex)}>
                                                                    <MaterialCommunityIcons name="trash-can" size={22} color={colors.danger} />
                                                                </TouchableOpacity>
                                                            )}
                                                        </View>

                                                        <SearchablePartSelector
                                                            parts={parts}
                                                            selectedPart={entry.cbf_part_number}
                                                            onSelectPart={(partNo) => selectPart(originalIndex, partNo)}
                                                            label="CBF Part Number"
                                                            showExternalScanner={true}
                                                        />

                                                        <TouchableOpacity
                                                            style={[styles.scanLocationBtn, { borderColor: colors.primary }]}
                                                            onPress={() => {
                                                                locationScanEntryIndexRef.current = originalIndex;
                                                                setLocationScanEntryIndex(originalIndex);
                                                                setLocationScannerVisible(true);
                                                            }}
                                                        >
                                                            <MaterialCommunityIcons name="qrcode-scan" size={18} color={colors.primary} />
                                                            <Text style={[styles.scanLocationText, { color: colors.primary }]}>Scan Location (Rack–Level–Bin)</Text>
                                                        </TouchableOpacity>

                                                        <View style={styles.row}>
                                                            <View style={styles.thirdInput}>
                                                                <Input label="Rack *" placeholder="X" value={entry.rack} onChangeText={(t) => updateEntry(originalIndex, 'rack', t)} />
                                                            </View>
                                                            <View style={styles.thirdInput}>
                                                                <Input label="Level *" placeholder="1" value={entry.level} onChangeText={(t) => updateEntry(originalIndex, 'level', t)} />
                                                            </View>
                                                            <View style={styles.thirdInput}>
                                                                <Input label="Bin *" placeholder="A" value={entry.bin} onChangeText={(t) => updateEntry(originalIndex, 'bin', t)} />
                                                            </View>
                                                        </View>

                                                        {autoFilled[originalIndex] && (
                                                            <Text style={{ fontSize: 12, color: colors.textSecondary, marginBottom: SPACING.sm }}>
                                                                Location filled in from the last count of this part. Change it if the part has moved.
                                                            </Text>
                                                        )}

                                                        <Input
                                                            label="Quantity *"
                                                            placeholder="Counted Qty"
                                                            keyboardType="numeric"
                                                            value={entry.quantity ? String(entry.quantity) : ''}
                                                            onChangeText={(t) => updateEntry(originalIndex, 'quantity', parseInt(t) || 0)}
                                                        />

                                                        <Button
                                                            title="Done Editing"
                                                            onPress={() => setEditingRowIndex(null)}
                                                            style={{ marginTop: SPACING.sm }}
                                                            variant="secondary"
                                                        />
                                                    </View>
                                                );
                                            }

                                            // View row
                                            return (
                                                <TouchableOpacity
                                                    key={originalIndex}
                                                    style={[styles.tableRow, { borderBottomColor: colors.border }]}
                                                    onPress={() => setEditingRowIndex(originalIndex)}
                                                >
                                                    <View style={styles.partCell}>
                                                        <PartThumb part={partDetails} size={32} />
                                                        <View style={{ flex: 1 }}>
                                                            <Text style={[styles.partNumberText, { color: colors.textPrimary }]} numberOfLines={1}>
                                                                {entry.cbf_part_number || '<Empty>'}
                                                            </Text>
                                                            {partDetails && (
                                                                <Text style={[styles.partDescText, { color: colors.textSecondary }]} numberOfLines={1}>
                                                                    {partDetails.part_description}
                                                                </Text>
                                                            )}
                                                        </View>
                                                    </View>
                                                    <Text style={[styles.cellText, { flex: 1, textAlign: 'center', color: colors.textPrimary }]}>{entry.rack || '-'}</Text>
                                                    <Text style={[styles.cellText, { flex: 1, textAlign: 'center', color: colors.textPrimary }]}>{entry.level || '-'}</Text>
                                                    <Text style={[styles.cellText, { flex: 1, textAlign: 'center', color: colors.textPrimary }]}>{entry.bin || '-'}</Text>
                                                    <Text style={[styles.cellText, { flex: 1, textAlign: 'right', color: colors.textPrimary }]}>{entry.quantity || 0}</Text>
                                                </TouchableOpacity>
                                            );
                                        })
                                    }
                                </View>
                            </ScrollView>
                        </Card>
                    )}

                    <View style={{ height: 24 }} />
                </ScrollView>

                {/* The actions stay on screen however long the list is (hundreds of parts): nobody scrolls to the bottom to add, submit or review. */}
                <View style={[styles.actionBar, { backgroundColor: colors.card, borderTopColor: colors.border }]}>
                    {!selectedViewDate && (
                        <>
                            <View style={styles.actionRow}>
                                <Button
                                    title="Add Entry"
                                    variant="secondary"
                                    onPress={() => { addEntry(); setEditingRowIndex(entries.length); }}
                                    icon={<MaterialCommunityIcons name="plus" size={20} color={colors.primary} />}
                                    style={styles.actionButton}
                                />
                                <Button
                                    title="Submit Inventory"
                                    onPress={() => handleSubmit(false)}
                                    loading={loading}
                                    style={styles.actionButton}
                                    icon={<MaterialCommunityIcons name="check" size={20} color={colors.primary} />}
                                />
                            </View>
                            <View style={styles.actionRow}>
                                <Button
                                    title="Save for Review"
                                    onPress={() => handleSubmit(true)}
                                    disabled={loading}
                                    variant="secondary"
                                    style={styles.actionButton}
                                    icon={<MaterialCommunityIcons name="content-save-outline" size={20} color={colors.textInverse} />}
                                />
                                <Button
                                    title={draftCount > 0 ? `Review (${draftCount})` : 'Review'}
                                    onPress={() => router.push('/transactions/inventory-review' as any)}
                                    variant="outline"
                                    style={styles.actionButton}
                                    icon={<MaterialCommunityIcons name="clipboard-check-outline" size={20} color={isDark ? colors.textPrimary : colors.primary} />}
                                />
                            </View>
                        </>
                    )}
                    {!!selectedViewDate && (
                        <Button
                            title={draftCount > 0 ? `Review Saved Counts (${draftCount})` : 'Review Saved Counts'}
                            onPress={() => router.push('/transactions/inventory-review' as any)}
                            variant="outline"
                            icon={<MaterialCommunityIcons name="clipboard-check-outline" size={20} color={isDark ? colors.textPrimary : colors.primary} />}
                        />
                    )}
                </View>
            </SafeAreaView>

            <QRScanner
                visible={locationScannerVisible}
                onClose={() => { setLocationScannerVisible(false); setLocationScanEntryIndex(null); locationScanEntryIndexRef.current = null; }}
                onScan={(data) => {
                    // Use ref (always current) instead of state (can be stale in closures)
                    const targetIndex = locationScanEntryIndexRef.current;
                    console.log('QR scanned:', data, 'targetIndex:', targetIndex);
                    if (targetIndex !== null) {
                        const segments = data.trim().split(/[-|\/]/);
                        if (segments.length >= 3) {
                            updateEntryFields(targetIndex, {
                                rack: segments[0].trim(),
                                level: segments[1].trim(),
                                bin: segments[2].trim(),
                            });
                        } else {
                            updateEntry(targetIndex, 'rack', data.trim());
                        }
                    }
                    locationScanEntryIndexRef.current = null;
                    setLocationScannerVisible(false);
                    setLocationScanEntryIndex(null);
                }}
                title="Scan Location QR (Rack–Level–Bin)"
            />
        </View >
    );
}

const styles = StyleSheet.create({
    container: {
        flex: 1,
    },
    loadingContainer: {
        flex: 1,
        justifyContent: 'center',
        alignItems: 'center',
        backgroundColor: COLORS.background,
    },
    content: {
        flex: 1,
        padding: SPACING.md,
    },
    infoRow: {
        flexDirection: 'row',
        gap: SPACING.md,
        marginBottom: SPACING.md,
    },
    infoCard: {
        flex: 1,
        alignItems: 'center',
        justifyContent: 'center',
    },
    infoValue: {
        fontSize: 16,
        fontWeight: '700',
        color: COLORS.textPrimary,
        marginTop: 4,
    },
    infoLabel: {
        fontSize: 12,
        color: COLORS.textSecondary,
    },
    entryCard: {
        borderLeftWidth: 4,
        borderLeftColor: COLORS.info, // Blue for Inventory
    },
    entryHeader: {
        flexDirection: 'row',
        justifyContent: 'space-between',
        alignItems: 'center',
        marginBottom: SPACING.md,
    },
    entryTitle: {
        fontSize: 16,
        fontWeight: '700',
        color: COLORS.info,
    },
    label: {
        fontSize: 14,
        fontWeight: '600',
        color: COLORS.primary,
        marginBottom: SPACING.xs,
    },
    dateButton: {
        flexDirection: 'row',
        justifyContent: 'space-between',
        alignItems: 'center',
        padding: SPACING.md,
        backgroundColor: COLORS.inputBackground,
        borderRadius: BORDER_RADIUS.md,
        borderWidth: 1,
        borderColor: COLORS.border,
    },
    dateText: {
        fontSize: 16,
        color: COLORS.textPrimary,
    },
    row: {
        flexDirection: 'row',
        gap: SPACING.md,
    },
    thirdInput: {
        flex: 1,
    },
    addButton: {
        marginBottom: SPACING.md,
    },
    submitButton: {
        marginBottom: SPACING.lg,
    },
    actionBar: {
        paddingHorizontal: SPACING.md,
        paddingTop: SPACING.sm,
        paddingBottom: SPACING.sm,
        borderTopWidth: 1,
        gap: SPACING.sm,
    },
    actionRow: {
        flexDirection: 'row',
        gap: SPACING.sm,
    },
    actionButton: {
        flex: 1,
    },
    viewSection: {
        marginBottom: SPACING.md,
    },
    sectionHeader: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.xs,
        marginBottom: SPACING.md,
    },
    sectionTitle: {
        fontSize: 16,
        fontWeight: '700',
    },
    dateDropdown: {
        flexDirection: 'row',
        justifyContent: 'space-between',
        alignItems: 'center',
        padding: SPACING.md,
        backgroundColor: COLORS.inputBackground,
        borderRadius: BORDER_RADIUS.md,
        borderWidth: 1,
        marginBottom: SPACING.sm,
    },
    dateDropdownText: {
        fontSize: 16,
    },
    dateList: {
        borderRadius: BORDER_RADIUS.md,
        borderWidth: 1,
        marginTop: -SPACING.sm,
        maxHeight: 200,
    },
    dateItem: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
        padding: SPACING.md,
        borderBottomWidth: 1,
        borderBottomColor: COLORS.border,
    },
    dateItemSelected: {
        borderLeftWidth: 4,
        borderLeftColor: COLORS.primary,
    },
    dateItemText: {
        fontSize: 14,
        fontWeight: '500',
    },
    divider: {
        flexDirection: 'row',
        alignItems: 'center',
        marginVertical: SPACING.lg,
    },
    dividerLine: {
        flex: 1,
        height: 1,
    },
    dividerText: {
        marginHorizontal: SPACING.md,
        fontSize: 14,
        fontWeight: '600',
    },
    scanLocationBtn: {
        flexDirection: 'row',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 8,
        borderWidth: 1,
        borderRadius: 8,
        borderStyle: 'dashed',
        paddingVertical: 10,
        marginBottom: 8,
        marginTop: 8,
    },
    scanLocationText: {
        fontSize: 13,
        fontWeight: '600',
    },
    searchContainer: {
        marginTop: SPACING.md,
    },
    tableScrollView: {
        maxHeight: 400,
        borderRadius: BORDER_RADIUS.md,
        overflow: 'hidden',
        borderWidth: 1,
        marginTop: SPACING.sm,
    },
    tableHeader: {
        flexDirection: 'row',
        paddingVertical: SPACING.sm,
        paddingHorizontal: SPACING.md,
        borderBottomWidth: 1,
        alignItems: 'center',
    },
    tableHeaderText: {
        fontSize: 12,
        fontWeight: 'bold',
        textTransform: 'uppercase',
    },
    tableRow: {
        flexDirection: 'row',
        paddingVertical: SPACING.md,
        paddingHorizontal: SPACING.md,
        borderBottomWidth: 1,
        alignItems: 'center',
    },
    partCell: {
        flex: 2,
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
        paddingRight: SPACING.sm,
    },
    partNumberText: {
        fontSize: 14,
        fontWeight: '700',
    },
    partDescText: {
        fontSize: 12,
        marginTop: 2,
    },
    cellText: {
        fontSize: 14,
        fontWeight: '600',
    },
    editCard: {
        padding: SPACING.md,
        borderRadius: BORDER_RADIUS.md,
        marginBottom: SPACING.sm,
        borderLeftWidth: 4,
        borderLeftColor: COLORS.info,
    },
    emptyState: {
        alignItems: 'center',
        justifyContent: 'center',
        paddingVertical: SPACING.xl,
        gap: SPACING.xs,
    },
    emptyStateText: {
        fontSize: 15,
        fontWeight: '600',
        marginTop: SPACING.sm,
    },
    emptyStateSubText: {
        fontSize: 13,
    },
});

