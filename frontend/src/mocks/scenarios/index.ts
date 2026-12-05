export const SCENARIOS: Record<string, { title: string; steps: string[] }> = {
  A: { title: 'Clarification + Why', steps: ['Tap “I need food today”', 'Can you cook? → No', 'Health? → Diabetes'] },
  B: { title: 'Replanning', steps: ['Finish scenario A', 'On the plan, tap “It\'s closed”'] },
  C: { title: 'Knowledge Q&A', steps: ['Tap “What does low sodium mean?”'] },
  D: { title: 'Situational question', steps: ['Tap “Where can I eat tonight?”', 'Photo ID? → No'] },
  E: { title: 'Skip', steps: ['Tap “I need food today”', 'Skip “Can you cook?”', 'Health? → None of these'] },
};
