import React, { useState, useMemo } from 'react';
import {
    View,
    Text,
    StyleSheet,
    FlatList,
    TouchableOpacity,
    Modal,
    SafeAreaView,
    TextInput,
} from 'react-native';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { getThemeColors, SPACING, BORDER_RADIUS, TYPOGRAPHY, SHADOWS } from '../constants/theme';
import { useTheme } from '../contexts/ThemeContext';
import QRScanner from './QRScanner';
import PartThumb from './ui/PartThumb';
import { showAlert } from '../lib/alert';

interface Part {
    cbf_part_no: string;
    vendor_part_no: string;
    finish: string;
    part_description: string;
    has_image?: boolean;
}

interface SearchablePartSelectorProps {
    parts: Part[];
    selectedPart: string;
    onSelectPart: (partNo: string) => void;
    label?: string;
    placeholder?: string;
    showExternalScanner?: boolean; // Show scanner button beside dropdown
}

export default function SearchablePartSelector({
    parts,
    selectedPart,
    onSelectPart,
    label = 'CBF Part Number',
    placeholder = 'Search by part number or description...',
    showExternalScanner = false,
}: SearchablePartSelectorProps) {
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);
    const [modalVisible, setModalVisible] = useState(false);
    const [searchQuery, setSearchQuery] = useState('');
    const [scannerVisible, setScannerVisible] = useState(false);

    // Get selected part details
    const selectedPartData = parts.find((p) => p.cbf_part_no === selectedPart);

    // Filter parts based on search query
    const filteredParts = useMemo(() => {
        if (!searchQuery.trim()) {
            return parts;
        }

        const query = searchQuery.toLowerCase();
        return parts.filter(
            (part) =>
                part.cbf_part_no.toLowerCase().includes(query) ||
                part.part_description.toLowerCase().includes(query) ||
                part.vendor_part_no.toLowerCase().includes(query) ||
                part.finish.toLowerCase().includes(query)
        );
    }, [searchQuery, parts]);

    const handleSelect = (partNo: string) => {
        onSelectPart(partNo);
        setModalVisible(false);
        setSearchQuery('');
    };

    const handleScan = (scannedData: string) => {
        const cleanedData = scannedData.trim();
        let part = parts.find((p) => p.cbf_part_no.toLowerCase() === cleanedData.toLowerCase());

        if (!part) {
            part = parts.find((p) => p.cbf_part_no.toLowerCase().includes(cleanedData.toLowerCase()));
        }

        if (!part) {
            part = parts.find((p) => cleanedData.toLowerCase().includes(p.cbf_part_no.toLowerCase()));
        }

        if (part) {
            onSelectPart(part.cbf_part_no);
            setModalVisible(false);
            setScannerVisible(false);
            showAlert('Success', `Part found: ${part.cbf_part_no}`);
        } else {
            showAlert(
                'Part Not Found',
                `Scanned: "${cleanedData}"\nNo matching part found.`,
                [{ text: 'Search Manually', onPress: () => setScannerVisible(false) }, { text: 'Scan Again', style: 'cancel' }]
            );
        }
    };

    return (
        <View style={styles.container}>
            <Text style={[styles.label, { color: colors.textSecondary }]}>{label} *</Text>

            <View style={styles.selectorRow}>
                <TouchableOpacity
                    style={[
                        styles.selector,
                        { backgroundColor: colors.inputBackground, borderColor: colors.border },
                    ]}
                    onPress={() => setModalVisible(true)}
                    activeOpacity={0.7}
                >
                    {/* The picture is the point of "display after selection" — always visible once a part is picked */}
                    {selectedPartData && (
                        <PartThumb part={selectedPartData} size={44} />
                    )}
                    <View style={styles.selectorContent}>
                        {selectedPartData ? (
                            <>
                                <Text style={[styles.selectedPartNo, { color: colors.textPrimary }]}>{selectedPartData.cbf_part_no}</Text>
                                <Text style={[styles.selectedPartDesc, { color: colors.textSecondary }]} numberOfLines={1}>
                                    {selectedPartData.part_description}
                                </Text>
                            </>
                        ) : (
                            <Text style={[styles.placeholderText, { color: colors.textSecondary }]}>Select a part...</Text>
                        )}
                    </View>
                    <MaterialCommunityIcons name="chevron-down" size={22} color={colors.textLight} />
                </TouchableOpacity>

                {showExternalScanner && (
                    <TouchableOpacity
                        style={[styles.scannerButton, { backgroundColor: colors.card, borderColor: colors.border }]}
                        onPress={() => setScannerVisible(true)}
                    >
                        <MaterialCommunityIcons name="qrcode-scan" size={22} color={colors.primary} />
                    </TouchableOpacity>
                )}
            </View>

            {/* Part Details - Show vendor and finish for quick verification */}
            {selectedPartData && (
                <View style={[styles.partDetails, { backgroundColor: colors.cardSecondary }]}>
                    <View style={styles.detailRow}>
                        <MaterialCommunityIcons name="package-variant" size={14} color={colors.textSecondary} />
                        <Text style={[styles.detailLabel, { color: colors.textSecondary }]}>Vendor:</Text>
                        <Text style={[styles.detailValue, { color: colors.textPrimary }]}>{selectedPartData.vendor_part_no || 'N/A'}</Text>
                    </View>
                    <View style={styles.detailRow}>
                        <MaterialCommunityIcons name="palette" size={14} color={colors.textSecondary} />
                        <Text style={[styles.detailLabel, { color: colors.textSecondary }]}>Finish:</Text>
                        <Text style={[styles.detailValue, { color: colors.textPrimary }]}>{selectedPartData.finish || 'N/A'}</Text>
                    </View>
                </View>
            )}

            <Modal
                visible={modalVisible}
                animationType="slide"
                onRequestClose={() => setModalVisible(false)}
            >
                <SafeAreaView style={[styles.modalContainer, { backgroundColor: colors.background }]}>
                    <View style={[styles.modalHeader, { backgroundColor: colors.card }]}>
                        <Text style={[styles.modalTitle, { color: colors.textPrimary }]}>Select Part</Text>
                        <TouchableOpacity onPress={() => setModalVisible(false)} style={[styles.closeBtn, { backgroundColor: colors.cardSecondary }]}>
                            <MaterialCommunityIcons name="close" size={22} color={colors.textPrimary} />
                        </TouchableOpacity>
                    </View>

                    <View style={[styles.searchContainer, { backgroundColor: colors.card, borderColor: colors.border }]}>
                        <MaterialCommunityIcons name="magnify" size={20} color={colors.textSecondary} />
                        <TextInput
                            style={[styles.searchInput, { color: colors.textPrimary }]}
                            placeholder={placeholder}
                            value={searchQuery}
                            onChangeText={setSearchQuery}
                            autoFocus
                            autoCapitalize="none"
                            autoCorrect={false}
                            placeholderTextColor={colors.textSecondary}
                        />
                        {searchQuery.length > 0 && (
                            <TouchableOpacity onPress={() => setSearchQuery('')}>
                                <MaterialCommunityIcons name="close-circle" size={20} color={colors.textSecondary} />
                            </TouchableOpacity>
                        )}
                    </View>

                    <View style={styles.resultCount}>
                        <Text style={[styles.resultCountText, { color: colors.textSecondary }]}>
                            {filteredParts.length} part{filteredParts.length !== 1 ? 's' : ''} found
                        </Text>
                    </View>

                    <FlatList
                        data={filteredParts}
                        keyExtractor={(item) => item.cbf_part_no}
                        contentContainerStyle={styles.listContent}
                        renderItem={({ item }) => {
                            const isSelected = item.cbf_part_no === selectedPart;
                            return (
                                <TouchableOpacity
                                    style={[
                                        styles.partItem,
                                        { backgroundColor: isSelected ? colors.accent + '12' : colors.card },
                                    ]}
                                    onPress={() => handleSelect(item.cbf_part_no)}
                                >
                                    <PartThumb part={item} size={48} />
                                    <View style={styles.partItemContent}>
                                        <Text style={[styles.partNo, { color: colors.textPrimary }]}>{item.cbf_part_no}</Text>
                                        <Text style={[styles.partDesc, { color: colors.textSecondary }]} numberOfLines={2}>
                                            {item.part_description}
                                        </Text>
                                        <View style={styles.partMeta}>
                                            <Text style={[styles.partMetaText, { color: colors.textLight }]}>Vendor: {item.vendor_part_no || '—'}</Text>
                                            <Text style={[styles.partMetaText, { color: colors.textLight }]}>• {item.finish || '—'}</Text>
                                        </View>
                                    </View>
                                    {isSelected && (
                                        <MaterialCommunityIcons name="check-circle" size={22} color={colors.success} />
                                    )}
                                </TouchableOpacity>
                            );
                        }}
                        ItemSeparatorComponent={() => <View style={[styles.separator, { backgroundColor: colors.border }]} />}
                        ListEmptyComponent={() => (
                            <View style={styles.emptyContainer}>
                                <MaterialCommunityIcons name="package-variant-closed" size={64} color={colors.border} />
                                <Text style={[styles.emptyText, { color: colors.textSecondary }]}>No parts found</Text>
                                <Text style={[styles.emptySubtext, { color: colors.textLight }]}>Try a different search term</Text>
                            </View>
                        )}
                    />
                </SafeAreaView>
            </Modal>

            <QRScanner
                visible={scannerVisible}
                onClose={() => setScannerVisible(false)}
                onScan={handleScan}
                title="Scan Part Number"
            />
        </View>
    );
}

const styles = StyleSheet.create({
    container: {
        marginBottom: SPACING.md,
    },
    label: {
        ...TYPOGRAPHY.label,
        marginBottom: SPACING.xs,
    },
    selectorRow: {
        flexDirection: 'row',
        gap: SPACING.sm,
        alignItems: 'center',
    },
    selector: {
        flex: 1,
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
        borderWidth: 1,
        borderRadius: BORDER_RADIUS.md,
        padding: SPACING.sm,
    },
    scannerButton: {
        width: 50,
        height: 50,
        borderRadius: BORDER_RADIUS.md,
        borderWidth: 1,
        alignItems: 'center',
        justifyContent: 'center',
    },
    selectorContent: {
        flex: 1,
    },
    selectedPartNo: {
        fontSize: 15,
        fontWeight: '700',
        marginBottom: 2,
    },
    selectedPartDesc: {
        fontSize: 13,
    },
    placeholderText: {
        fontSize: 15,
    },
    modalContainer: {
        flex: 1,
    },
    modalHeader: {
        flexDirection: 'row',
        justifyContent: 'space-between',
        alignItems: 'center',
        padding: SPACING.md,
        ...SHADOWS.sm,
    },
    modalTitle: {
        fontSize: 18,
        fontWeight: '700',
    },
    closeBtn: {
        width: 34,
        height: 34,
        borderRadius: BORDER_RADIUS.md,
        alignItems: 'center',
        justifyContent: 'center',
    },
    searchContainer: {
        flexDirection: 'row',
        alignItems: 'center',
        margin: SPACING.md,
        padding: 12,
        borderRadius: BORDER_RADIUS.md,
        borderWidth: 1,
        gap: 8,
    },
    searchInput: {
        flex: 1,
        fontSize: 16,
    },
    resultCount: {
        paddingHorizontal: SPACING.md,
        paddingBottom: SPACING.sm,
    },
    resultCountText: {
        fontSize: 13,
    },
    listContent: {
        paddingBottom: SPACING.xl,
    },
    partItem: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
        padding: SPACING.md,
    },
    partItemContent: {
        flex: 1,
    },
    partNo: {
        fontSize: 15,
        fontWeight: '700',
        marginBottom: 3,
    },
    partDesc: {
        fontSize: 13,
        marginBottom: 5,
    },
    partMeta: {
        flexDirection: 'row',
        gap: 8,
    },
    partMetaText: {
        fontSize: 11.5,
    },
    separator: {
        height: 1,
    },
    emptyContainer: {
        alignItems: 'center',
        justifyContent: 'center',
        padding: 48,
    },
    emptyText: {
        fontSize: 17,
        fontWeight: '600',
        marginTop: 16,
    },
    emptySubtext: {
        fontSize: 13,
        marginTop: 4,
    },
    partDetails: {
        marginTop: SPACING.xs,
        padding: SPACING.sm,
        borderRadius: BORDER_RADIUS.sm,
        gap: 4,
    },
    detailRow: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: 6,
    },
    detailLabel: {
        fontSize: 12,
        fontWeight: '500',
    },
    detailValue: {
        fontSize: 12,
        fontWeight: '600',
        flex: 1,
    },
});
