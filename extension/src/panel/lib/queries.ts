import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo } from "react";
import { api } from "./api";
import { isOpenStatus, itemDate, meetingEnd } from "./format";
import type {
    ApprovalItem,
    MeetingPatch,
    SyncRange,
    TaskHistory,
    TaskPatch,
} from "./types";

export const queryKeys = {
    dashboard: ["dashboard"] as const,
    events: ["events"] as const,
    taskHistory: ["task-history"] as const,
};

const POLL_MS = 60_000;

export function useDashboard(refetchInterval = POLL_MS) {
    return useQuery({ queryKey: queryKeys.dashboard, queryFn: api.dashboard, refetchInterval });
}

export function useEvents(scope: string, enabled: boolean) {
    return useQuery({ queryKey: [...queryKeys.events, scope], queryFn: api.events, refetchInterval: POLL_MS, enabled });
}

export function useTaskHistory(scope: string, enabled: boolean) {
    return useQuery({
        queryKey: [...queryKeys.taskHistory, scope],
        enabled,
        queryFn: api.taskHistory,
        refetchInterval: POLL_MS,
    });
}

function useRefreshAll() {
    const client = useQueryClient();
    return () =>
        Promise.all([
            client.invalidateQueries({ queryKey: queryKeys.dashboard }),
            client.invalidateQueries({ queryKey: queryKeys.events }),
            client.invalidateQueries({ queryKey: ["calendar-agenda"] }),
            client.invalidateQueries({ queryKey: queryKeys.taskHistory }),
        ]);
}

const byDateAsc = (a: string | null, b: string | null) => {
    if (!a) return b ? 1 : 0;
    if (!b) return -1;
    return new Date(a).getTime() - new Date(b).getTime();
};

export function useWorkspace() {
    const dashboard = useDashboard();
    const scope = dashboard.data?.google.connection_id ?? "loading";
    const events = useEvents(scope, dashboard.isSuccess);
    const taskHistory = useTaskHistory(scope, dashboard.isSuccess);

    const derived = useMemo(() => {
        const meetings = events.data ?? [];
        const tasks = dashboard.data?.tasks ?? [];
        const now = Date.now();

        const approvals: ApprovalItem[] = [
            ...meetings
                .filter((m) => isOpenStatus(m.status) && meetingEnd(m).getTime() > now)
                .map((record) => ({ kind: "meeting" as const, record })),
            ...tasks
                .filter((t) => isOpenStatus(t.status))
                .map((record) => ({ kind: "deadline" as const, record })),
        ].sort((a, b) => byDateAsc(itemDate(a), itemDate(b)));

        const active = meetings.filter((m) => !["cancelled", "rejected", "expired", "dismissed"].includes(m.status));
        const upcoming = active
            .filter((m) => meetingEnd(m).getTime() >= now)
            .sort((a, b) => byDateAsc(a.starts_at, b.starts_at));
        const conflicts = active.filter((m) => m.conflict && meetingEnd(m).getTime() > now);
        const history: ApprovalItem[] = meetings
            .filter(
                (m) =>
                    !isOpenStatus(m.status) &&
                    (m.status !== "confirmed" || m.calendar_synced),
            )
            .map((record) => ({ kind: "meeting" as const, record }));
        history.push(
            ...(taskHistory.data ?? [])
                .filter(
                    (task: TaskHistory) =>
                        !isOpenStatus(task.status) &&
                        (task.status !== "confirmed" || task.google_tasks_synced),
                )
                .map((record) => ({ kind: "deadline" as const, record })),
        );
        history.sort((a, b) => byDateAsc(itemDate(b), itemDate(a)));

        return { approvals, upcoming, conflicts, history };
    }, [dashboard.data, events.data, taskHistory.data]);

    return {
        google: dashboard.data?.google,
        meetings: events.data ?? [],
        ...derived,
        isLoading: dashboard.isPending || events.isPending || taskHistory.isPending,
        isFetching: dashboard.isFetching || events.isFetching || taskHistory.isFetching,
        hasData:
            dashboard.data !== undefined &&
            events.data !== undefined &&
            taskHistory.data !== undefined,
        error: dashboard.error ?? events.error ?? taskHistory.error,
        refetch: () =>
            Promise.all([dashboard.refetch(), events.refetch(), taskHistory.refetch()]),
    };
}

export interface ConfirmOptions {
    attendees?: string[];
    calendar_account?: string;
}

export interface StatusOutcome {
    googleSynced: boolean;
    invited: string[];
    account: string;
}

export function useSetStatus(
    onSuccess: (outcome: StatusOutcome, status: "confirmed" | "cancelled" | "rejected") => void,
) {
    const refresh = useRefreshAll();
    return useMutation({
        mutationFn: async ({
            item,
            status,
            options,
        }: {
            item: ApprovalItem;
            status: "confirmed" | "cancelled" | "rejected";
            options?: ConfirmOptions;
        }): Promise<StatusOutcome> => {
            if (item.kind === "meeting") {
                const result = await api.setMeetingStatus(item.record.id, status, options);
                return {
                    googleSynced: Boolean(result.calendar_synced),
                    invited: result.invited ?? [],
                    account: result.calendar_account ?? "",
                };
            }
            const result = await api.setTaskStatus(item.record.id, status);
            return { googleSynced: Boolean(result.google_tasks_synced), invited: [], account: "" };
        },
        onSuccess: (outcome, { status }) => onSuccess(outcome, status),
        onSettled: refresh,
    });
}

export function useOrigin(kind: "meeting" | "deadline", id: string, enabled: boolean) {
    return useQuery({
        queryKey: ["origin", kind, id],
        queryFn: () => api.origin(kind, id),
        enabled,
        staleTime: 60_000,
        retry: false,
    });
}

/** EV-04: traz para a EunomIA o que foi alterado ou excluído direto no Google Calendar. */
export function useCalendarReconcile(enabled: boolean, onChange: (updated: number, cancelled: number) => void) {
    const refresh = useRefreshAll();
    const query = useQuery({
        queryKey: ["calendar-reconcile"],
        queryFn: api.reconcileCalendar,
        enabled,
        refetchInterval: 120_000,
        refetchOnWindowFocus: true,
        retry: false,
        staleTime: 30_000,
    });
    const { data } = query;
    const signature = data ? `${data.updated}:${data.cancelled}:${query.dataUpdatedAt}` : "";
    useEffect(() => {
        if (!data || (!data.updated && !data.cancelled)) return;
        void refresh();
        onChange(data.updated, data.cancelled);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [signature]);
    return query;
}

export function useRestoreMeeting() {
    const refresh = useRefreshAll();
    return useMutation({
        mutationFn: (id: string) => api.setMeetingStatus(id, "pending"),
        onSettled: refresh,
    });
}

export function useEditItem() {
    const refresh = useRefreshAll();
    return useMutation({
        mutationFn: (
            input:
                | { kind: "meeting"; id: string; patch: MeetingPatch }
                | { kind: "deadline"; id: string; patch: TaskPatch },
        ) =>
            input.kind === "meeting"
                ? api.editMeeting(input.id, input.patch)
                : api.editTask(input.id, input.patch),
        onSuccess: refresh,
    });
}

export function useAddDraft() {
    const refresh = useRefreshAll();
    return useMutation({
        mutationFn: (item: ApprovalItem) =>
            item.kind === "meeting" ? api.addMeeting(item.record) : api.addTask(item.record),
        onSuccess: refresh,
    });
}

export function useSyncEmails() {
    const refresh = useRefreshAll();
    return useMutation({
        mutationKey: ["sync-emails"],
        mutationFn: (range: SyncRange) => api.syncEmails(range),
        onSuccess: refresh,
    });
}

export function useRefresh() {
    return useRefreshAll();
}
