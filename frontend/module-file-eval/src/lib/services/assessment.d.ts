/** Subset of the file_evaluation responses displayed by the two LTI screens. */
export type Deadline = number | string | null | undefined;
export type AssignmentPlacement = 'system_prompt' | 'submission' | 'none';

export interface Member {
	student_id: string;
	student_name?: string | null;
	identity_review?: boolean | number;
	joined_at?: number;
	sent_to_moodle?: number;
}

export interface Grade {
	ai_score: number | null;
	ai_comment: string | null;
	score: number | null;
	comment: string | null;
}

interface Submission {
	file_submission: {
		id: string;
		file_name: string;
		uploaded_by: string;
		uploaded_at: number;
		file_size?: number | null;
		group_code?: string | null;
		group_display_name?: string | null;
		evaluation_status?: string | null;
		student_note?: string | null;
	};
	member_count: number;
	grade: Grade | null;
}

export interface LearnerSubmission extends Submission {
	student_submission: Member;
	is_group_leader: boolean;
}

export interface Review extends Submission {
	previous_review?: { file_name: string; reviewed_at: number; grade: Grade } | null;
	members: Member[];
}

interface ActivityView {
	activity_id: number;
	activity_info: {
		title?: string;
		context_title?: string;
		context_id?: string;
		description?: string;
		course_name?: string;
		owner_display?: string;
		org_name?: string;
		lms_origin?: string;
		deadline?: Deadline;
		timezone?: string;
		submissions_closed?: boolean;
		deadline_needs_review?: boolean;
		upload_limit_bytes?: number;
		is_owner: boolean; can_manage: boolean;
		creator_access?: { creator_user_id: number; organization_name?: string; user_name: string }[];
		created_at?: string | number;
	};
	setup_config: {
		language?: string;
		submission_type?: 'group' | 'individual';
		max_group_size?: number;
		assignment_to_evaluator?: AssignmentPlacement;
		evaluator_id?: string | number | null;
	};
}

export interface LearnerView extends ActivityView {
	submission: LearnerSubmission | null;
	can_submit: boolean;
}

export interface InstructorView extends ActivityView {
	submissions: Review[];
	stats: {
		total_submissions: number;
		evaluated: number;
		graded: number;
		sent_to_moodle: number;
	};
}

export interface Status {
	overall_status: 'in_progress' | 'completed_with_errors' | 'completed' | 'idle' | 'error';
	counts: { pending: number; processing: number; completed: number; error: number };
}

interface Receipt {
	success: boolean;
	error?: string;
	error_code?: string;
}

export interface GradeSync extends Receipt {
	results?: (Receipt & { student_id: string })[];
}
