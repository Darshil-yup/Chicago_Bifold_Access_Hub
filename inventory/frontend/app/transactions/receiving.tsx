import React, { useState, useEffect } from 'react';
import {
    View,
    Text,
    StyleSheet,
    SafeAreaView,
    ScrollView,
    Alert,
    TouchableOpacity,
    ActivityIndicator,
} from 'react-native';
import { useRouter } from 'expo-router';
import storage from '../../utils/storage';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import apiClient, { hubClient, generateTxnId } from '../../lib/api';
import SearchablePartSelector from '../../components/SearchablePartSelector';
import SearchableProjectSelector from '../../components/SearchableProjectSelector';
import { getThemeColors, COLORS, SPACING, BORDER_RADIUS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';
import Card from '../../components/ui/Card';
import Button from '../../components/ui/Button';
import Input from '../../components/ui/Input';
import AppHeader from '../../components/ui/AppHeader';
import { useMasterData } from '../../contexts/MasterDataContext';
import ProjectPartsViewer from '../../components/ProjectPartsViewer';
import SuccessModal from '../../components/ui/SuccessModal';

interface Part {
    cbf_part_no: string;
    vendor_part_no: string;
    finish: string;
    part_description: string;
}

interface Project {
    project_number: string;
    project_name: string;
}

interface ReceivingEntry {
    cbf_part_number: string;
    quantity: number;
}

export default function ReceivingScreen() {
    const router = useRouter();
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);
    const { parts, projects, ensureDataLoaded } = useMasterData();
    const [user, setUser] = useState<any>(null);
    const [selectedProject, setSelectedProject] = useState('');
    const [entries, setEntries] = useState<ReceivingEntry[]>([
        { cbf_part_number: '', quantity: 0 },
    ]);
    const [loading, setLoading] = useState(false);
    const [loadingData, setLoadingData] = useState(true);
    const [successModal, setSuccessModal] = useState<{ visible: boolean; count: number }>({ visible: false, count: 0 });

    useEffect(() => {
        loadUserAndData();
    }, []);

    const loadUserAndData = async () => {
        try {
            const userData = await storage.getItem('user');
            if (!userData) { router.replace('/auth/login' as any); return; }
            setUser(JSON.parse(userData));
            await ensureDataLoaded();
            setLoadingData(false);
        } catch (error) {
            console.error('Error loading data:', error);
            Alert.alert('Error', 'Failed to load data');
            setLoadingData(false);
        }
    };

    const addEntry = () => {
        setEntries([...entries, { cbf_part_number: '', quantity: 0 }]);
    };

    const removeEntry = (index: number) => {
        const newEntries = entries.filter((_, i) => i !== index);
        setEntries(newEntries);
    };

    const updateEntry = (index: number, field: keyof ReceivingEntry, value: any) => {
        const newEntries = [...entries];
        newEntries[index] = { ...newEntries[index], [field]: value };
        setEntries(newEntries);
    };

    const handleSubmit = async () => {
        if (!selectedProject) {
            Alert.alert('Error', 'Please select a project');
            return;
        }

        const validEntries = entries.filter(e => e.cbf_part_number && e.quantity > 0);
        if (validEntries.length === 0) {
            Alert.alert('Error', 'Please add at least one part with quantity');
            return;
        }

        setLoading(true);

        const client_txn_id = generateTxnId();

        try {
            await hubClient.post('/api/queue', {
                transaction_type: 'receiving',
                employee_name: user.name,
                client_txn_id,
                payload: {
                    employee: user.name,
                    project: selectedProject,
                    items: validEntries.map((entry) => ({
                        part: entry.cbf_part_number,
                        qty: entry.quantity,
                    })),
                },
            });

            setSuccessModal({ visible: true, count: validEntries.length });
        } catch (error: any) {
            console.error('Error submitting receiving:', error);
            Alert.alert('Error', 'Failed to submit receiving');
        } finally {
            setLoading(false);
        }
    };

    if (loadingData) {
        return (
            <View style={[styles.loadingContainer, { backgroundColor: colors.background }]}>
                <ActivityIndicator size="large" color={colors.accent} />
            </View>
        );
    }

    return (
        <View style={{ flex: 1, backgroundColor: colors.background }}>
            <SafeAreaView style={styles.container}>
                <AppHeader showBackButton />

                <ScrollView style={styles.content}>
                    <SuccessModal
                        visible={successModal.visible}
                        title="Receiving Recorded!"
                        message="Stock has been successfully received and logged."
                        detail={`${successModal.count} part(s) added to inventory`}
                        color="#10b981"
                        onClose={() => { setSuccessModal({ visible: false, count: 0 }); router.back(); }}
                        confirmLabel="Done"
                    />
                    <View style={styles.infoRow}>
                        <Card style={styles.infoCard}>
                            <MaterialCommunityIcons name="truck-delivery" size={24} color={colors.accent} />
                            <Text style={[styles.infoValue, { color: colors.textPrimary }]}>Receiving</Text>
                            <Text style={[styles.infoLabel, { color: colors.textSecondary }]}>Type</Text>
                        </Card>
                        <Card style={styles.infoCard}>
                            <MaterialCommunityIcons name="account" size={24} color={colors.accent} />
                            <Text style={[styles.infoValue, { color: colors.textPrimary }]}>{user?.name?.split(' ')[0]}</Text>
                            <Text style={[styles.infoLabel, { color: colors.textSecondary }]}>Employee</Text>
                        </Card>
                    </View>

                    <Card>
                        <SearchableProjectSelector
                            projects={projects}
                            selectedProject={selectedProject}
                            onSelectProject={setSelectedProject}
                        />
                    </Card>

                    {selectedProject && (
                        <ProjectPartsViewer
                            projectNumber={selectedProject}
                            transactionType="receiving"
                            entries={entries}
                            onEntriesChange={(newEntries) => {
                                setEntries(newEntries as ReceivingEntry[]);
                            }}
                            parts={parts}
                        />
                    )}


                    <Button
                        title="Submit Receiving"
                        onPress={handleSubmit}
                        loading={loading}
                        style={styles.submitButton}
                        icon={<MaterialCommunityIcons name="check" size={20} color={COLORS.primary} />}
                    />

                    <View style={{ height: 40 }} />
                </ScrollView>
            </SafeAreaView>
        </View>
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
        borderLeftColor: COLORS.success, // Use Green for Receiving (coming in)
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
        color: COLORS.success,
    },
    addButton: {
        marginBottom: SPACING.md,
    },
    submitButton: {
        marginBottom: SPACING.lg,
    },
});

