// @ts-nocheck — mechanical extract; deps bag is untyped Record
/**
 * Discuss + execute wave body for social group/DM send (non-freeGroupMode path).
 * Extracted from shellSend; deps bag may use getters/setters for mutable fields.
 */
export async function runDiscussExecuteFlow(d: Record<string, any>): Promise<void> {
  type Slot = any;
    // The send layer already routed this turn with the model's structured
    // intent. Work arrives with a harness plan; DMs/legacy arrive without one.
    d.harnessPlan = d.presetHarnessPlan ?? null;
    const announceHarness = () => {
      if (!d.harnessPlan) return;
      d.harnessNotices.push({
        id: d.uid("sys"),
        role: "system",
        text: d.formatHarnessNotice(d.harnessPlan, d.rosterForPrompt, d.loadLocale()),
        at: Date.now(),
        collaboration: true,
      });
      d.paint();
    };
    const park = (s: (typeof d.slots)[number]) => {
      s.silent = true;
      s.decided = true;
      s.stage = "done";
    };
    let operatorId: string | undefined;
    let floorExecuted = false;
    if (d.harnessPlan?.phase === "work") {
      const jobs = new Map(
        d.harnessPlan.assignments
          .filter((item) => item.role === "owner" || item.role === "worker")
          .map((item) => [item.agentId, item.task] as const),
      );
      for (const s of d.slots) {
        const task = jobs.get(s.agent.id);
        if (!task) {
          park(s);
          (s as any)._tasks = [];
          continue;
        }
        (s as any)._tasks = [task];
        park(s);
      }
      if (d.harnessPlan.topology === "solo") {
        operatorId = d.harnessPlan.assignments.find((item) => item.role === "owner")?.agentId;
      }
      announceHarness();
    } else if (d.harnessPlan?.phase === "talk") {
      const speakerIds = new Set(d.harnessPlan.assignments.map((item) => item.agentId));
      for (const s of d.slots) {
        if (!speakerIds.has(s.agent.id)) park(s);
      }
      announceHarness();
      for (const assignment of d.harnessPlan.assignments) {
        if (d.ac.signal.aborted || d.turnPaused) break;
        const speaker = d.slots.find((s) => s.agent.id === assignment.agentId);
        if (!speaker) continue;
        const spoken = await d.runDiscussTurn(speaker);
        if (d.pauseForUserInput(speaker.agent.name, d.confirmationText(speaker.agent.id, spoken))) break;
      }
    }
    if (
      d.harnessPlan?.phase !== "work" &&
      d.harnessPlan?.phase !== "talk" &&
      (!d.harnessPlan || d.scheduleRequest || d.harnessPlan.topology === "solo")
    ) {
    // Chat: after each new bubble, every other member judges again.
    // A work order stays with one operator and does not open that floor.
    const namedTurn = d.mentionedIds.size > 0 && !d.turn?.everyone && !d.multiVoice;
    let discussOrder = namedTurn
      ? d.slots.filter((s) => d.mentionedIds.has(s.agent.id))
      : [...d.slots];
    const capabilityTurn = d.isCapabilityQuestion(d.raw || d.text);
    if (!operatorId && d.executionRequested && !d.turn?.everyone && d.mentionedIds.size <= 1) {
      const byDuty = [...d.slots]
        .map((slot, index) => ({ slot, index, score: d.dutyScore(slot.agent, d.raw || d.text) }))
        .sort((a, b) => b.score - a.score || a.index - b.index)[0]?.slot.agent.id;
      const lastAuthor = d.isAuthorCallback(d.raw || d.text)
        ? [...(d.liveBoard?.tasks || [])].reverse().find((task) => task.status === "done" && task.ownerId)?.ownerId
        : "";
      const authorKnown = Boolean(lastAuthor && d.slots.some((slot) => slot.agent.id === lastAuthor));
      operatorId = d.mentionedIds.size === 1
        ? [...d.mentionedIds][0]
        : authorKnown
          ? String(lastAuthor)
          : byDuty;
    }
    const soloOwnerId = operatorId;
    if (d.reactionFloor && d.isGroupGreeting(d.raw || d.text)) {
      // 你好 / 大家好: every member answers once. Do not ask a judge that can silence the group.
      for (const s of d.slots) {
        if (d.ac.signal.aborted || d.turnPaused) break;
        (s as { _forceSpeak?: boolean })._forceSpeak = true;
        await d.runDiscussTurn(s, false);
        (s as { _forceSpeak?: boolean })._forceSpeak = false;
      }
      for (const s of d.slots) {
        s.streaming = false;
        s.stage = "done";
        if (!s.decided) {
          s.decided = true;
          s.silent = !String(s.text || "").trim();
        }
      }
      d.setAgentLive((prev) => {
        const next = { ...prev };
        for (const s of d.slots) {
          const cur = next[s.agent.id];
          if (!cur || !d.isActiveAgentPhase(cur.phase)) continue;
          next[s.agent.id] = {
            ...cur,
            phase: "done",
            summary: "已回复",
            updatedAt: Date.now(),
          };
        }
        return next;
      });
      d.paint();
    } else if (d.reactionFloor) {
      let latestAuthorId = "";
      const reactionCap = d.maxReactionTurns(d.slots.length);
      let reactions = 0;
      d.paint();
      while (!d.ac.signal.aborted && !d.turnPaused && reactions < reactionCap) {
        const order = d.planReactionOrder(
          d.slots.map((slot) => ({ id: slot.agent.id })),
          { latestAuthorId, addressedIds: d.mentionedIds },
        );
        let spoke = false;
        for (const id of order) {
          if (d.ac.signal.aborted || d.turnPaused) break;
          const speaker = d.slots.find((slot) => slot.agent.id === id);
          if (!speaker) continue;
          const spoken = await d.runDiscussTurn(speaker, false);
          if (d.pauseForUserInput(speaker.agent.name, d.confirmationText(speaker.agent.id, spoken))) break;
          if (!spoken) continue;
          latestAuthorId = speaker.agent.id;
          spoke = true;
          reactions += 1;
          break;
        }
        if (!spoke || d.turnPaused) break;
      }
    } else {
    if (!d.multiVoice && !d.turn?.everyone && operatorId && d.mentionedIds.size <= 1) {
      discussOrder = d.slots.filter((slot) => slot.agent.id === operatorId);
    } else if (!d.multiVoice && !d.turn?.everyone && !namedTurn && d.soloSpeakerId) {
      discussOrder = d.slots.filter((slot) => slot.agent.id === d.soloSpeakerId);
    } else if (operatorId) {
      discussOrder.sort((a, b) => Number(b.agent.id === operatorId) - Number(a.agent.id === operatorId));
    }
    const called = new Set(discussOrder.map((slot) => slot.agent.id));
    for (const s of d.slots) {
      if (called.has(s.agent.id)) continue;
      s.stage = "done";
      s.decided = true;
      s.silent = true;
      s.streaming = false;
    }
    d.paint();
    for (const s of discussOrder) {
      if (d.ac.signal.aborted) break;
      const asked = new Set(
        d.peerDiscuss.flatMap((r) => d.extractNominees(r.text, d.discussRoster, r.agentId)),
      );
      const focused =
        capabilityTurn ||
        Boolean(soloOwnerId) ||
        (d.executionRequested && d.mentionedIds.size > 0 && !d.turn?.everyone);
      if (focused) (s as { _peerHandoff?: boolean })._peerHandoff = asked.has(s.agent.id);
      const execute = Boolean(
        d.executionRequested && operatorId && s.agent.id === operatorId && d.peerDiscuss.length === 0,
      );
      const spoken = await d.runDiscussTurn(s, execute);
      if (execute && !s.silent) floorExecuted = true;
      if (focused) (s as { _peerHandoff?: boolean })._peerHandoff = false;
      if (d.pauseForUserInput(s.agent.name, d.confirmationText(s.agent.id, spoken))) break;
    }

          // A locked operation stays with one person. Do not open a second speaker.
    let lastPendingKey = "";
    let discussStall = 0;
    while (!d.reactionFloor && !namedTurn && !operatorId && !d.ac.signal.aborted && !d.turnPaused) {
      if (d.discussHasOwner(d.peerDiscuss, d.slots)) {
        const pendingEarly = d.findPendingDiscussIds(d.peerDiscuss, d.discussRoster);
        if (!pendingEarly.length) break;
      }
      const pendingIds = d.findPendingDiscussIds(d.peerDiscuss, d.discussRoster);
      if (!pendingIds.length) break;
      const pendingKey = pendingIds.slice().sort().join(",");
      const beforeLen = d.peerDiscuss.length;
      if (pendingKey === lastPendingKey) break; // same pending set → no progress
      lastPendingKey = pendingKey;
      for (const id of pendingIds) {
        if (d.ac.signal.aborted) break;
        let s = d.slots.find((x) => x.agent.id === id);
        if (!s) {
          const agent = d.rosterForPrompt.find((a) => a.id === id);
          if (!agent) continue;
          s = {
            id: d.uid("m"),
            agent,
            text: "",
            streaming: false,
            silent: true,
            decided: false,
            replyConfirmed: false,
            reasoning: "",
            reasoningStreaming: false,
            stage: "reading",
          };
          d.slots.push(s);
        }
        (s as { _peerHandoff?: boolean })._peerHandoff = true;
        const spoken = await d.runDiscussTurn(s);
        (s as { _peerHandoff?: boolean })._peerHandoff = false;
        if (d.pauseForUserInput(s.agent.name, d.confirmationText(s.agent.id, spoken))) break;
      }
      if (d.peerDiscuss.length === beforeLen) break; // no new discuss bubbles
    }
    }
    }
    if (d.optionalReply && !d.turnExclusive && !d.ac.signal.aborted && !d.turnPaused) {
      d.commitBoardFromSlots(d.slots);
      d.flushSlotsToCommitted();

      const boardOwners = (d.liveBoard?.tasks || [])
        .filter((t) => t.status === "open" && t.ownerId)
        .map((t) => String(t.ownerId));
      const discussRosterMini = d.rosterForPrompt.map((a) => ({ id: a.id, name: a.name }));
      const discussHasTaskLine = d.peerDiscuss.some(
        (r) => d.tasksClaimedInText(String(r.text || "")).length > 0,
      );
      // If an agent violated the planning protocol by promising a future
      // action without a TASK line, turn that commitment into the same
      // concrete user request. This is capability-agnostic and means the
      // second wave cannot quietly end after a "let me check" message.
      const deferredCommitters = new Set(
        d.peerDiscuss
          .filter(
            (r) =>
              d.hasUnfinishedActionCommitment(String(r.text || "")) &&
              !d.agentAsksForUserInput(String(r.text || "")),
          )
          .map((r) => r.agentId),
      );
      for (const s of d.slots) {
        if (!deferredCommitters.has(s.agent.id)) continue;
        const existing = (((s as any)._tasks as string[]) || []).filter(Boolean);
        if (!existing.length) (s as any)._tasks = [d.text];
      }
      const hasDeferredWork = d.executionRequested && deferredCommitters.size > 0;
      // Chat, questions, and @ handoffs stay in the discussion. Tools start
      // only for an explicit work order, a claimed TASK, or an open board item.
      const needsExecuteWave =
        !floorExecuted &&
        (d.harnessPlan?.phase === "talk"
          ? false
          : d.harnessPlan?.phase === "work" ||
            (!d.lightweightSocialTurn &&
              !d.collectiveGreeting &&
              !d.directAnswerTurn &&
              (boardOwners.length > 0 ||
                discussHasTaskLine ||
                d.executionRequested ||
                hasDeferredWork)));
      if (!needsExecuteWave) {
        // Every non-silent decision has already been published as a normal
        // group message. Do not replay it here: a chat bubble must never
        // vanish and reappear merely because routing has finished.
        for (const s of d.slots) {
          s.streaming = false;
          s.reasoningStreaming = false;
          if (!s.decided) {
            s.decided = true;
            s.silent = !String(s.text || "").trim();
          }
        }
        d.paint();
      } else {
      const harnessWorkers = d.harnessPlan?.phase === "work"
        ? d.harnessPlan.assignments
            .filter((item) => item.role === "owner" || item.role === "worker")
            .map((item) => d.slots.find((s) => s.agent.id === item.agentId))
            .filter((s): s is Slot => Boolean(s))
        : [];
      const operatorSlot = operatorId ? d.slots.find((s) => s.agent.id === operatorId) : undefined;
      if (operatorSlot) {
        const existing = (((operatorSlot as any)._tasks as string[]) || []).filter(Boolean);
        if (!existing.length) (operatorSlot as any)._tasks = [d.text];
        operatorSlot.stage = "executing";
        operatorSlot.streaming = true;
        d.paint();
      }
      const execSlots = operatorSlot
        ? [operatorSlot]
        : harnessWorkers.length
          ? harnessWorkers
          : d.resolveExecSlots(d.slots, d.peerDiscuss, {
            userText: d.text,
            mentionedIds: d.mentionedIds,
            boardOwnerIds: boardOwners,
            roster: discussRosterMini,
          });
      // The execution queue may become parallel only for independent,
      // non-mutating claims (see canRunTasksInParallel).
      const readyExec = execSlots.slice();
      const claimantIds = new Set(readyExec.map((s) => s.agent.id));
      if (readyExec.length && !d.ac.signal.aborted) {
        // Non-executors: park as decided/silent so status UI ignores them.
        for (const s of d.slots) {
          if (claimantIds.has(s.agent.id)) continue;
          s.streaming = false;
          s.silent = true;
          s.decided = true;
          s.replyConfirmed = false;
          s.text = "";
          s.reasoning = "";
          s.reasoningStreaming = false;
        }
        // Executors wait in queue: parked decided so status UI stays quiet.
        for (const s of readyExec) {
          s.id = d.uid("m");
          s.streaming = false;
          s.silent = true;
          s.replyConfirmed = false;
          s.text = "";
          s.reasoning = "";
          s.reasoningStreaming = false;
          s.decided = true;
          s.stage = "queued";
          (s as any)._facts = [];
          (s as any)._tasks = ((s as any)._tasks as string[]) || [];
          (s as any)._doneTasks = [];
          d.setAgentLive((prev) => ({
            ...prev,
            [s.agent.id]: {
              ...prev[s.agent.id],
              phase: "queued",
              tools: [],
              summary: "排队中…",
              updatedAt: Date.now(),
            },
          }));
        }
        d.paint();
        const executeSlot = async (s: Slot) => {
          if (d.ac.signal.aborted || d.turnPaused) return;
          s.silent = false;
          s.decided = false;
          s.replyConfirmed = true;
          (s as { _clearedToSpeak?: boolean })._clearedToSpeak = true;
          s.streaming = true;
          s.stage = "executing";
          d.setAgentLive((prev) => ({
            ...prev,
            [s.agent.id]: {
              ...prev[s.agent.id],
              phase: "executing",
              tools: [],
              summary: "输出中…",
              updatedAt: Date.now(),
            },
          }));
          d.paint();
          try {
            await d.runOne(s, 2);
          } finally {
            s.streaming = false;
            s.stage = "done";
            if (!s.decided) {
              s.decided = true;
              s.silent = true;
              s.replyConfirmed = false;
            }
            d.setAgentLive((prev) => ({
              ...prev,
              [s.agent.id]: {
                ...prev[s.agent.id],
                phase: "done",
                tools: prev[s.agent.id]?.tools || [],
                summary: prev[s.agent.id]?.summary || (s.silent ? "已跳过" : "已完成"),
                updatedAt: Date.now(),
              },
            }));
            d.paint();
          }
        };
        // Independent, read-only assignments run concurrently.  The safety
        // predicate above keeps effects and overlapping work serialized.
        const parallel = d.harnessPlan?.phase === "work"
          ? d.harnessPlan.topology === "parallel" && d.canRunTasksInParallel(readyExec)
          : d.canRunTasksInParallel(readyExec);
        if (parallel) {
          await Promise.all(readyExec.map((s) => executeSlot(s)));
          if (readyExec.some((s) => d.pauseForUserInput(s.agent.name, d.confirmationText(s.agent.id, String(s.text || ""))))) return;
        } else {
          for (const s of readyExec) {
            await executeSlot(s);
            if (d.harnessPlan?.topology === "sequential") {
              const satisfied = (s as { _goalSatisfied?: boolean })._goalSatisfied === true;
              const blocked = (s as { _goalBlocked?: boolean })._goalBlocked === true;
              const known = (s as { _goalKnown?: boolean })._goalKnown === true;
              // The next member waits until this step is actually finished.
              if (known && !satisfied && !blocked) break;
            }
            const step = d.cleanDisplayText(String(s.text || "")).trim();
            if (d.harnessPlan?.topology === "sequential") {
              if (!s.silent && step && !d.isNearDuplicateBubble(s.agent.id, step, d.committedMsgs)) {
                d.committedMsgs.push({
                  id: s.id,
                  role: "agent",
                  agentId: s.agent.id,
                  agentName: s.agent.name,
                  text: step,
                  streaming: false,
                  reading: false,
                  reasoning: (s.reasoning || "").trim() || undefined,
                  reasoningStreaming: false,
                  browserUrl: s.browserUrl || undefined,
                  browserBusy: s.browserBusy,
                  at: Date.now(),
                });
                s.text = "";
                s.reasoning = "";
                s.silent = true;
                s.decided = true;
                s.browserUrl = undefined;
                s.browserBusy = undefined;
                d.paint();
              }
            }
            if (d.pauseForUserInput(s.agent.name, d.confirmationText(s.agent.id, step))) return;
          }
        }
        // Belt: nothing left "输出中" after the queue.
        for (const s of readyExec) {
          s.streaming = false;
          s.stage = "done";
          if (!s.decided) {
            s.decided = true;
            s.silent = true;
          }
        }
        d.paint();
        d.commitBoardFromSlots(readyExec);
        // Commit first execute bubbles (deduped) before any continue pass.
        for (const s of readyExec) {
          const raw = d.cleanDisplayText(String(s.text || "")).trim();
          if (!s.silent && raw) {
            const msg = {
              id: s.id,
              role: "agent" as const,
              agentId: s.agent.id,
              agentName: s.agent.name,
              text: raw,
              streaming: false,
              reading: false,
              reasoning: (s.reasoning || "").trim() || undefined,
              reasoningStreaming: false,
              browserUrl: s.browserUrl || undefined,
              browserBusy: s.browserBusy,
              at: Date.now(),
            };
            const fp = d.msgFingerprint(String(msg.agentId || ""), String(msg.text || ""));
            if (
              !fp.endsWith("::") &&
              !d.committedMsgs.some((m) => d.msgFingerprint(String(m.agentId || ""), String(m.text || "")) === fp) &&
              !d.isNearDuplicateBubble(String(msg.agentId || ""), String(msg.text || ""), d.committedMsgs)
            ) {
              d.committedMsgs.push(msg);
            }
            s.text = "";
            s.reasoning = "";
            s.silent = true;
            s.decided = true;
            s.browserUrl = undefined;
            s.browserBusy = undefined;
          }
        }
        d.paint();

        // Parallel workers expose their individual evidence first, then one
        // existing member integrates it into a single user-facing result.
        // This is a response role for the current turn, not a permanent
        // leader and not another task assignment.
        const verifierId = d.harnessPlan?.assignments.find((item) => item.role === "verifier")?.agentId;
        if ((parallel || verifierId) && !d.ac.signal.aborted) {
          const synthesisSlot = (verifierId ? d.slots.find((s) => s.agent.id === verifierId) : undefined)
            || (parallel
              ? [...readyExec].sort((a, b) => d.dutyScore(b.agent, d.text) - d.dutyScore(a.agent, d.text))[0]
              : undefined);
          if (synthesisSlot) {
            synthesisSlot.id = d.uid("m");
            synthesisSlot.text = "";
            synthesisSlot.reasoning = "";
            synthesisSlot.silent = false;
            synthesisSlot.decided = false;
            synthesisSlot.replyConfirmed = false;
            synthesisSlot.streaming = true;
            synthesisSlot.stage = "executing";
            (synthesisSlot as any)._tasks = [];
            d.setAgentLive((prev) => ({
              ...prev,
              [synthesisSlot.agent.id]: {
                ...prev[synthesisSlot.agent.id],
                phase: "synthesizing",
                tools: [],
                summary: "正在汇总并行任务结果…",
                updatedAt: Date.now(),
              },
            }));
            d.paint();
            await d.runOne(synthesisSlot, 2, { synthesis: true });
            synthesisSlot.streaming = false;
            synthesisSlot.stage = "done";
            const synthesis = d.cleanDisplayText(String(synthesisSlot.text || "")).trim();
            if (!synthesisSlot.silent && synthesis && !d.isNearDuplicateBubble(synthesisSlot.agent.id, synthesis, d.committedMsgs)) {
              d.committedMsgs.push({
                id: synthesisSlot.id,
                role: "agent",
                agentId: synthesisSlot.agent.id,
                agentName: synthesisSlot.agent.name,
                text: synthesis,
                streaming: false,
                reading: false,
                reasoning: (synthesisSlot.reasoning || "").trim() || undefined,
                reasoningStreaming: false,
                browserUrl: synthesisSlot.browserUrl || undefined,
                browserBusy: synthesisSlot.browserBusy,
                at: Date.now(),
              });
            }
            synthesisSlot.text = "";
            synthesisSlot.reasoning = "";
            synthesisSlot.silent = true;
            synthesisSlot.decided = true;
            d.paint();
          }
        }

        let execStall = 0;
        let goalPasses = 0;
        const committedFp = new Set(
          d.committedMsgs.map((m) => d.msgFingerprint(String(m.agentId || ""), String(m.text || ""))),
        );
        const pushUniqueCommitted = (msg: (typeof d.committedMsgs)[number]) => {
          const fp = d.msgFingerprint(String(msg.agentId || ""), String(msg.text || ""));
          if (fp.endsWith("::") || committedFp.has(fp)) return false;
          if (d.isNearDuplicateBubble(String(msg.agentId || ""), String(msg.text || ""), d.committedMsgs)) return false;
          committedFp.add(fp);
          d.committedMsgs.push(msg);
          return true;
        };
// Keep executing while shared-board tasks remain open (Stop aborts).
        while (!d.ac.signal.aborted) {
          {
            const rosterMini = d.rosterForPrompt.map((a) => ({ id: a.id, name: a.name }));
            const texts = d.committedMsgs
              .filter((m) => m.role === "agent" && (m.text || "").trim())
              .map((m) => String(m.text || ""));
            if (d.agentsConfirmedUserTaskDone(d.liveBoard, texts, rosterMini)) break;
          }
          const openOwners = (d.liveBoard?.tasks || [])
            .filter((t) => t.status === "open" && t.ownerId)
            .map((t) => String(t.ownerId));
          if (!openOwners.length) break;
          // The backend judge already spent its own continuation budget
          // inside the turn. Two social passes are enough to act on a
          // "continue" verdict; more only re-polishes finished work.
          if (goalPasses >= 2) break;
          const ownerSlots = d.slots.filter((s) => openOwners.includes(s.agent.id));
          if (
            ownerSlots.length > 0 &&
            ownerSlots.every((s) => (s as { _goalSatisfied?: boolean })._goalSatisfied === true)
          ) {
            break;
          }
          if (
            ownerSlots.length > 0 &&
            ownerSlots.every((s) => Boolean((s as { _goalBlocked?: boolean })._goalBlocked))
          ) {
            break;
          }
          goalPasses += 1;
          const sequentialOrder = d.harnessPlan?.topology === "sequential"
            ? (d.harnessPlan.assignments || [])
                .filter((item) => item.role === "owner" || item.role === "worker")
                .map((item) => item.agentId)
            : [];
          const sequentialOwner = sequentialOrder.find((id) => openOwners.includes(id));
          const contSlots = d.slots.filter((s) => {
            if (!openOwners.includes(s.agent.id)) return false;
            if (operatorId && s.agent.id !== operatorId) return false;
            if (sequentialOwner && s.agent.id !== sequentialOwner) return false;
            return true;
          });
          if (!contSlots.length) break;
          for (const s of contSlots) {
            s.id = d.uid("m");
            s.text = "";
            s.reasoning = "";
            s.streaming = true;
            s.stage = "executing";
            s.silent = false;
            s.decided = false;
            s.replyConfirmed = false;
            s.reasoningStreaming = false;
            const prevTasks = (((s as any)._tasks as string[]) || []).filter(Boolean);
            (s as any)._tasks = prevTasks.length
              ? prevTasks
              : (d.liveBoard?.tasks || [])
                  .filter((t) => t.status === "open" && t.ownerId === s.agent.id)
                  .map((t) => String((t as any).title || (t as any).text || (t as any).label || "继续执行"))
                  .slice(0, 3);
            d.setAgentLive((prev) => ({
              ...prev,
              [s.agent.id]: {
                ...prev[s.agent.id],
                phase: "executing",
                tools: [],
                summary: "继续执行中…",
                updatedAt: Date.now(),
              },
            }));
          }
          d.paint();
          for (const s of contSlots) {
            if (d.ac.signal.aborted || d.turnPaused) break;
            s.replyConfirmed = true;
            (s as { _clearedToSpeak?: boolean })._clearedToSpeak = true;
            await d.runOne(s, 2);
            if (d.pauseForUserInput(s.agent.name, d.confirmationText(s.agent.id, String(s.text || "")))) return;
          }
          d.commitBoardFromSlots(contSlots);
          // Flush new completion bubbles; near-duplicates do not count as progress.
          let added = 0;
          for (const s of contSlots) {
            const raw = d.cleanDisplayText(String(s.text || "")).trim();
            if (!s.silent && raw) {
              const ok = pushUniqueCommitted({
                id: s.id,
                role: "agent",
                agentId: s.agent.id,
                agentName: s.agent.name,
                text: raw,
                streaming: false,
                reading: false,
                reasoning: (s.reasoning || "").trim() || undefined,
                reasoningStreaming: false,
                browserUrl: s.browserUrl || undefined,
                browserBusy: s.browserBusy,
                at: Date.now(),
              });
              if (ok) added += 1;
              s.text = "";
              s.reasoning = "";
              s.silent = true;
              s.decided = true;
              s.browserUrl = undefined;
              s.browserBusy = undefined;
            }
          }
          d.paint();
          if (added === 0) {
            execStall += 1;
          } else {
            execStall = 0;
          }
          if (execStall >= 4 && contSlots.every((s) => (s as { _goalBlocked?: boolean })._goalBlocked)) {
            break;
          }
        }
        // The same operation is not handed to another member.
        const handledHandoffMsgIds = new Set<string>();
        let handoffStall = 0;
        while (!operatorId && d.harnessPlan?.phase !== "work" && !d.ac.signal.aborted) {
          {
            const rosterMini = d.rosterForPrompt.map((a) => ({ id: a.id, name: a.name }));
            const texts = d.committedMsgs
              .filter((m) => m.role === "agent" && (m.text || "").trim())
              .map((m) => String(m.text || ""));
            if (d.agentsConfirmedUserTaskDone(d.liveBoard, texts, rosterMini)) break;
          }
          const recent = d.committedMsgs
            .filter((m) => m.role === "agent" && (m.text || "").trim())
            .slice(-12);
          // Only follow handoffs from d.messages we have not acted on yet.
          const fresh = recent.filter((m) => m.id && !handledHandoffMsgIds.has(String(m.id)));
          if (!fresh.length) break;

          const rosterMini = d.rosterForPrompt.map((a) => ({ id: a.id, name: a.name }));
          const last = recent[recent.length - 1];
          const fromLast = last
            ? d.findHandoffAgentIds(String(last.text || ""), rosterMini, String(last.agentId || ""))
            : [];
          // Prefer latest message's @targets; else any fresh handoff targets.
          let runIds = fromLast;
          if (!runIds.length) {
            const ids = new Set<string>();
            for (const m of fresh) {
              for (const id of d.findHandoffAgentIds(String(m.text || ""), rosterMini, String(m.agentId || ""))) {
                ids.add(id);
              }
            }
            runIds = [...ids];
          }
          if (!runIds.length) {
            // Mark fresh d.messages handled even if no target parsed — avoid re-scan forever.
            for (const m of fresh) handledHandoffMsgIds.add(String(m.id));
            break;
          }
          // Don't immediately re-run the author of the latest handoff ask.
          if (last?.agentId) {
            runIds = runIds.filter((id) => id !== String(last.agentId));
          }
          if (!runIds.length) {
            for (const m of fresh) handledHandoffMsgIds.add(String(m.id));
            break;
          }

          const contSlots = d.slots.filter((s) => runIds.includes(s.agent.id));
          if (!contSlots.length) {
            for (const m of fresh) handledHandoffMsgIds.add(String(m.id));
            break;
          }

          const beforeCount = d.committedMsgs.length;
          for (const s of contSlots) {
            s.id = d.uid("m");
            s.text = "";
            s.reasoning = "";
            s.streaming = true;
            s.stage = "executing";
            s.silent = false;
            s.decided = false;
            s.replyConfirmed = false;
            s.reasoningStreaming = false;
            const prevTasks = (((s as any)._tasks as string[]) || []).filter(Boolean);
            if (!prevTasks.length) {
              s.streaming = false;
              s.silent = true;
              s.decided = true;
              s.stage = "done";
              continue;
            }
            (s as any)._tasks = prevTasks;
            d.setAgentLive((prev) => ({
              ...prev,
              [s.agent.id]: {
                ...prev[s.agent.id],
                phase: "executing",
                tools: [],
                summary: "接手推进中…",
                updatedAt: Date.now(),
              },
            }));
          }
          d.paint();
          for (const s of contSlots) {
            if (d.ac.signal.aborted || d.turnPaused) break;
            if (!(((s as any)._tasks as string[]) || []).length) continue;
            s.replyConfirmed = true;
            (s as { _clearedToSpeak?: boolean })._clearedToSpeak = true;
            await d.runOne(s, 2);
            if (d.pauseForUserInput(s.agent.name, d.confirmationText(s.agent.id, String(s.text || "")))) break;
          }
          d.commitBoardFromSlots(contSlots);
          for (const s of contSlots) {
            const raw = d.cleanDisplayText(String(s.text || "")).trim();
            if (!s.silent && raw) {
              const msg = {
                id: s.id,
                role: "agent" as const,
                agentId: s.agent.id,
                agentName: s.agent.name,
                text: raw,
                streaming: false,
                reading: false,
                reasoning: (s.reasoning || "").trim() || undefined,
                reasoningStreaming: false,
                browserUrl: s.browserUrl || undefined,
                browserBusy: s.browserBusy,
                at: Date.now(),
              };
              pushUniqueCommitted(msg);
              s.text = "";
              s.reasoning = "";
              s.silent = true;
              s.decided = true;
              s.browserUrl = undefined;
              s.browserBusy = undefined;
            }
          }
          d.paint();
          for (const m of fresh) handledHandoffMsgIds.add(String(m.id));
          {
            const rosterMini = d.rosterForPrompt.map((a) => ({ id: a.id, name: a.name }));
            const texts = d.committedMsgs
              .filter((m) => m.role === "agent" && (m.text || "").trim())
              .map((m) => String(m.text || ""));
            if (d.agentsConfirmedUserTaskDone(d.liveBoard, texts, rosterMini)) break;
          }
          if (d.committedMsgs.length === beforeCount) {
            handoffStall += 1;
            if (handoffStall >= 1) break; // near-dup / no new unique bubbles → stop
          } else {
            handoffStall = 0;
          }
        }
        if (d.harnessPlan?.phase === "work" && d.harnessPlan.topology !== "solo" && !d.ac.signal.aborted && !d.turnPaused) {
          const before = d.currentHarnessDiagnosis();
          const repair = before?.innerRepair;
          if (before && repair) {
            d.harnessPrior = before;
            const owner = d.slots.find((s) => s.agent.id === repair.agentId);
            if (owner) {
              d.harnessRepair = repair.note;
              d.harnessRepaired = true;
              const owned = d.harnessPlan.assignments.find((item) => item.agentId === owner.agent.id && (item.role === "owner" || item.role === "worker"));
              (owner as any)._tasks = [owned?.task || d.text];
              owner.id = d.uid("m");
              owner.text = "";
              owner.reasoning = "";
              owner.silent = false;
              owner.decided = false;
              owner.replyConfirmed = false;
              owner.streaming = true;
              owner.stage = "executing";
              d.noteAgentActivity(owner.agent, "execute", "上一轮协作没有交付，改为单人完成");
              await d.runOne(owner, 2);
              const repaired = d.cleanDisplayText(String(owner.text || "")).trim();
              if (!owner.silent && repaired && !d.isNearDuplicateBubble(owner.agent.id, repaired, d.committedMsgs)) {
                d.committedMsgs.push({
                  id: owner.id,
                  role: "agent",
                  agentId: owner.agent.id,
                  agentName: owner.agent.name,
                  text: repaired,
                  streaming: false,
                  reading: false,
                  reasoning: (owner.reasoning || "").trim() || undefined,
                  reasoningStreaming: false,
                  browserUrl: owner.browserUrl || undefined,
                  browserBusy: owner.browserBusy,
                  at: Date.now(),
                });
              }
              owner.text = "";
              owner.reasoning = "";
              owner.silent = true;
              owner.decided = true;
              owner.streaming = false;
              owner.stage = "done";
              d.paint();
            }
          }
        }

      }
      } // end needsExecuteWave else
    }

}
