import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { http } from "./api";
import { useRefreshAll } from "./queries";
import type { Briefing, Followup, FollowupDraft, Reminder, SnoozeKind, SnoozeOption, TaskPlan } from "./types";

export interface ProductivitySummary {
    reminders_due: number;
    followups_open: number;
    followups_overdue: number;
}

export const productivityApi = {
    summary: () => http.get<ProductivitySummary>("/api/productivity/summary").then((r) => r.data),
    followups: () => http.get<{ followups: Followup[] }>("/api/followups").then((r) => r.data.followups),
    setFollowup: (id: string, status: "open" | "resolved_by_user" | "dismissed") =>
        http.patch<Followup>(`/api/followups/${id}`, { status }).then((r) => r.data),
    draft: (id: string) =>
        http.post<FollowupDraft>(`/api/followups/${id}/draft`, null, { timeout: 60_000 }).then((r) => r.data),
    reminders: () => http.get<{ reminders: Reminder[] }>("/api/reminders").then((r) => r.data.reminders),
    completeReminder: (id: string) => http.post<Reminder>(`/api/reminders/${id}/done`).then((r) => r.data),
    deleteReminder: (id: string) => http.delete(`/api/reminders/${id}`).then((r) => r.data),
    snoozeOptions: () => http.get<{ options: SnoozeOption[] }>("/api/snooze/options").then((r) => r.data.options),
    snooze: (kind: SnoozeKind, id: string, until: string) =>
        http.post("/api/snooze", { kind, id, until }).then((r) => r.data),
    unsnooze: (kind: SnoozeKind, id: string) => http.delete(`/api/snooze/${kind}/${id}`).then((r) => r.data),
    briefing: (id: string, summary: boolean) =>
        http.get<Briefing>(`/api/events/${id}/briefing`, { params: { summary }, timeout: summary ? 60_000 : 20_000 })
            .then((r) => r.data),
    addPreparation: (id: string, title: string) =>
        http.post(`/api/events/${id}/preparation`, { title }).then((r) => r.data),
    plan: (days: number) => http.get<TaskPlan>("/api/planning", { params: { days }, timeout: 45_000 }).then((r) => r.data),
    reserve: (taskId: string, startsAt: string, endsAt: string) =>
        http.post<{ event_id: string; title: string }>("/api/planning/reserve",
            { task_id: taskId, starts_at: startsAt, ends_at: endsAt }, { timeout: 45_000 }).then((r) => r.data),
    /** Duração estimada usada pelo planejamento (15 a 480 minutos). */
    estimate: (taskId: string, minutes: number) =>
        http.post<{ id: string; estimate_minutes: number }>(`/api/tasks/${taskId}/estimate`, { estimate_minutes: minutes })
            .then((r) => r.data),
};

export const productivityKeys = {
    summary: ["productivity", "summary"] as const,
    followups: ["productivity", "followups"] as const,
    reminders: ["productivity", "reminders"] as const,
    snoozeOptions: ["productivity", "snooze-options"] as const,
};

function useRefreshProductivity() {
    const client = useQueryClient();
    const refresh = useRefreshAll();
    return async () => {
        await client.invalidateQueries({ queryKey: ["productivity"] });
        await refresh();
    };
}

export function useProductivitySummary(enabled: boolean) {
    return useQuery({ queryKey: productivityKeys.summary, queryFn: productivityApi.summary, enabled,
                      refetchInterval: 60_000, retry: false });
}

export function useFollowups(enabled: boolean) {
    return useQuery({ queryKey: productivityKeys.followups, queryFn: productivityApi.followups, enabled, retry: false });
}

export function useReminders(enabled: boolean) {
    return useQuery({ queryKey: productivityKeys.reminders, queryFn: productivityApi.reminders, enabled,
                      refetchInterval: 60_000, retry: false });
}

export function useSnoozeOptions(enabled: boolean) {
    return useQuery({ queryKey: productivityKeys.snoozeOptions, queryFn: productivityApi.snoozeOptions, enabled,
                      staleTime: 60_000, retry: false });
}

export function useSnooze() {
    const refresh = useRefreshProductivity();
    return useMutation({
        mutationFn: ({ kind, id, until }: { kind: SnoozeKind; id: string; until: string | null }) =>
            until ? productivityApi.snooze(kind, id, until) : productivityApi.unsnooze(kind, id),
        onSettled: refresh,
    });
}

export function useFollowupStatus() {
    const refresh = useRefreshProductivity();
    return useMutation({
        mutationFn: ({ id, status }: { id: string; status: "open" | "resolved_by_user" | "dismissed" }) =>
            productivityApi.setFollowup(id, status),
        onSettled: refresh,
    });
}

export function useReminderActions() {
    const refresh = useRefreshProductivity();
    const complete = useMutation({ mutationFn: productivityApi.completeReminder, onSettled: refresh });
    const remove = useMutation({ mutationFn: productivityApi.deleteReminder, onSettled: refresh });
    return { complete, remove };
}

export function useBriefing(id: string, enabled: boolean) {
    return useQuery({ queryKey: ["productivity", "briefing", id], queryFn: () => productivityApi.briefing(id, false),
                      enabled, retry: false, staleTime: 30_000 });
}

export function useAddPreparation(id: string) {
    const refresh = useRefreshProductivity();
    return useMutation({ mutationFn: (title: string) => productivityApi.addPreparation(id, title), onSettled: refresh });
}

export function useReserveBlock() {
    const refresh = useRefreshProductivity();
    return useMutation({
        mutationFn: ({ taskId, start, end }: { taskId: string; start: string; end: string }) =>
            productivityApi.reserve(taskId, start, end),
        onSettled: refresh,
    });
}

export function isSnoozed(until: string | null | undefined, now = Date.now()) {
    return Boolean(until && new Date(until).getTime() > now);
}
