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
import { COLORS, SPACING, BORDER_RADIUS, TYPOGRAPHY } from '../constants/theme';

interface Project {
    project_number: string;
    project_name: string;
    status?: string; // 'open' (active job) | 'close'
}

interface SearchableProjectSelectorProps {
    projects: Project[];
    selectedProject: string; // project_number
    onSelectProject: (projectNumber: string) => void;
    label?: string;
}

export default function SearchableProjectSelector({
    projects,
    selectedProject,
    onSelectProject,
    label = 'Project',
}: SearchableProjectSelectorProps) {
    const [modalVisible, setModalVisible] = useState(false);
    const [searchQuery, setSearchQuery] = useState('');
    const [showAll, setShowAll] = useState(false);

    // Active jobs = status 'open' (released for fab .. ready to ship). If no
    // project carries a status (older data / mode "all"), everything is active.
    const activeProjects = useMemo(() => {
        const active = projects.filter((p) => p.status === 'open');
        return active.length > 0 ? active : projects;
    }, [projects]);
    const hasHidden = activeProjects.length < projects.length;

    const baseList = showAll ? projects : activeProjects;

    // Filter the visible base list by the search query
    const filteredProjects = useMemo(() => {
        if (!searchQuery.trim()) {
            return baseList;
        }
        const query = searchQuery.toLowerCase();
        return baseList.filter(
            (project) =>
                project.project_name.toLowerCase().includes(query) ||
                project.project_number.toLowerCase().includes(query)
        );
    }, [searchQuery, baseList]);

    const selectedProjectObj = useMemo(() => {
        return projects.find((p) => p.project_number === selectedProject);
    }, [projects, selectedProject]);

    const handleSelect = (projectNumber: string) => {
        onSelectProject(projectNumber);
        setModalVisible(false);
        setSearchQuery('');
    };

    return (
        <View style={styles.container}>
            <Text style={styles.label}>{label} *</Text>

            <TouchableOpacity
                style={styles.selector}
                onPress={() => setModalVisible(true)}
            >
                <View style={styles.selectorContent}>
                    {selectedProjectObj ? (
                        <Text style={styles.selectedProject}>
                            {selectedProjectObj.project_name} (#{selectedProjectObj.project_number})
                        </Text>
                    ) : selectedProject ? (
                        <Text style={styles.selectedProject}>{selectedProject}</Text>
                    ) : (
                        <Text style={styles.placeholderText}>Select a project...</Text>
                    )}
                </View>
                <MaterialCommunityIcons name="chevron-down" size={24} color={COLORS.textSecondary} />
            </TouchableOpacity>

            <Modal
                visible={modalVisible}
                animationType="slide"
                onRequestClose={() => setModalVisible(false)}
            >
                <SafeAreaView style={styles.modalContainer}>
                    <View style={styles.modalHeader}>
                        <Text style={styles.modalTitle}>Select Project</Text>
                        <TouchableOpacity onPress={() => setModalVisible(false)}>
                            <MaterialCommunityIcons name="close" size={28} color={COLORS.textPrimary} />
                        </TouchableOpacity>
                    </View>

                    <View style={styles.searchContainer}>
                        <MaterialCommunityIcons name="magnify" size={20} color={COLORS.textSecondary} />
                        <TextInput
                            style={styles.searchInput}
                            placeholder="Search projects..."
                            value={searchQuery}
                            onChangeText={setSearchQuery}
                            autoFocus
                            autoCapitalize="none"
                            autoCorrect={false}
                            placeholderTextColor={COLORS.textSecondary}
                        />
                        {searchQuery.length > 0 && (
                            <TouchableOpacity onPress={() => setSearchQuery('')}>
                                <MaterialCommunityIcons name="close-circle" size={20} color={COLORS.textSecondary} />
                            </TouchableOpacity>
                        )}
                    </View>

                    {hasHidden && (
                        <View style={styles.toggleRow}>
                            <TouchableOpacity
                                style={[styles.toggleBtn, !showAll && styles.toggleBtnActive]}
                                onPress={() => setShowAll(false)}
                            >
                                <Text style={[styles.toggleText, !showAll && styles.toggleTextActive]}>
                                    Active jobs ({activeProjects.length})
                                </Text>
                            </TouchableOpacity>
                            <TouchableOpacity
                                style={[styles.toggleBtn, showAll && styles.toggleBtnActive]}
                                onPress={() => setShowAll(true)}
                            >
                                <Text style={[styles.toggleText, showAll && styles.toggleTextActive]}>
                                    All projects ({projects.length})
                                </Text>
                            </TouchableOpacity>
                        </View>
                    )}

                    <View style={styles.resultCount}>
                        <Text style={styles.resultCountText}>
                            {filteredProjects.length} project{filteredProjects.length !== 1 ? 's' : ''}
                            {!showAll && hasHidden ? ' · active only' : ''}
                        </Text>
                        {!showAll && hasHidden && filteredProjects.length === 0 && searchQuery.trim().length > 0 && (
                            <TouchableOpacity onPress={() => setShowAll(true)}>
                                <Text style={styles.showAllHint}>Not here? Search all projects →</Text>
                            </TouchableOpacity>
                        )}
                    </View>

                    <FlatList
                        data={filteredProjects}
                        keyExtractor={(item) => item.project_number}
                        renderItem={({ item }) => (
                            <TouchableOpacity
                                style={[
                                    styles.projectItem,
                                    item.project_number === selectedProject && styles.projectItemSelected,
                                ]}
                                onPress={() => handleSelect(item.project_number)}
                            >
                                <View style={styles.projectItemContent}>
                                    <Text style={styles.projectName}>{item.project_name}</Text>
                                    <Text style={styles.projectNumber}>#{item.project_number}</Text>
                                </View>
                                {item.project_number === selectedProject && (
                                    <MaterialCommunityIcons name="check-circle" size={24} color={COLORS.success} />
                                )}
                            </TouchableOpacity>
                        )}
                        ItemSeparatorComponent={() => <View style={styles.separator} />}
                        ListEmptyComponent={() => (
                            <View style={styles.emptyContainer}>
                                <MaterialCommunityIcons name="folder-open" size={64} color={COLORS.border} />
                                <Text style={styles.emptyText}>No projects found</Text>
                                <Text style={styles.emptySubtext}>Try a different search term</Text>
                            </View>
                        )}
                    />
                </SafeAreaView>
            </Modal>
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
        color: COLORS.primary,
    },
    selector: {
        flexDirection: 'row',
        alignItems: 'center',
        justifyContent: 'space-between',
        borderWidth: 1,
        borderColor: COLORS.border,
        borderRadius: BORDER_RADIUS.md,
        padding: SPACING.md,
        backgroundColor: COLORS.inputBackground,
    },
    selectorContent: {
        flex: 1,
    },
    selectedProject: {
        fontSize: 16,
        fontWeight: '500',
        color: COLORS.textPrimary,
    },
    placeholderText: {
        fontSize: 16,
        color: COLORS.textSecondary,
    },
    modalContainer: {
        flex: 1,
        backgroundColor: COLORS.background,
    },
    modalHeader: {
        flexDirection: 'row',
        justifyContent: 'space-between',
        alignItems: 'center',
        padding: SPACING.md,
        backgroundColor: COLORS.card,
        borderBottomWidth: 1,
        borderBottomColor: COLORS.border,
    },
    modalTitle: {
        fontSize: 20,
        fontWeight: 'bold',
        color: COLORS.textPrimary,
    },
    searchContainer: {
        flexDirection: 'row',
        alignItems: 'center',
        backgroundColor: COLORS.card,
        margin: SPACING.md,
        padding: 12,
        borderRadius: BORDER_RADIUS.md,
        borderWidth: 1,
        borderColor: COLORS.border,
        gap: 8,
    },
    searchInput: {
        flex: 1,
        fontSize: 16,
        color: COLORS.textPrimary,
    },
    toggleRow: {
        flexDirection: 'row',
        gap: SPACING.sm,
        paddingHorizontal: SPACING.md,
        paddingBottom: SPACING.sm,
    },
    toggleBtn: {
        flex: 1,
        paddingVertical: 8,
        borderRadius: BORDER_RADIUS.md,
        borderWidth: 1,
        borderColor: COLORS.border,
        alignItems: 'center',
        backgroundColor: COLORS.card,
    },
    toggleBtnActive: {
        backgroundColor: COLORS.primary,
        borderColor: COLORS.primary,
    },
    toggleText: {
        fontSize: 13,
        fontWeight: '600',
        color: COLORS.textSecondary,
    },
    toggleTextActive: {
        color: '#fff',
    },
    resultCount: {
        paddingHorizontal: SPACING.md,
        paddingBottom: SPACING.sm,
    },
    resultCountText: {
        fontSize: 14,
        color: COLORS.textSecondary,
    },
    showAllHint: {
        fontSize: 13,
        color: COLORS.primary,
        fontWeight: '600',
        marginTop: 6,
    },
    projectItem: {
        flexDirection: 'row',
        alignItems: 'center',
        padding: SPACING.md,
        backgroundColor: COLORS.card,
    },
    projectItemSelected: {
        backgroundColor: '#f0fdf4',
    },
    projectItemContent: {
        flex: 1,
    },
    projectName: {
        fontSize: 16,
        fontWeight: '600',
        color: COLORS.textPrimary,
        marginBottom: 4,
    },
    projectNumber: {
        fontSize: 14,
        color: COLORS.textSecondary,
    },
    separator: {
        height: 1,
        backgroundColor: COLORS.border,
    },
    emptyContainer: {
        alignItems: 'center',
        justifyContent: 'center',
        padding: 48,
    },
    emptyText: {
        fontSize: 18,
        fontWeight: '600',
        color: COLORS.textSecondary,
        marginTop: 16,
    },
    emptySubtext: {
        fontSize: 14,
        color: COLORS.textLight,
        marginTop: 4,
    },
});
