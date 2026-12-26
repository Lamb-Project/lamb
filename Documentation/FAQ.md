# Teacher and administrator FAQ for LAMB 0.9

This guide follows the 0.9 Creator and native LTI activity. The example uses a fictional field course. Use synthetic submissions while learning the workflow.

## What am I setting up?

- An **assistant** combines teaching instructions, a language model and, optionally, sources. The **model** produces the answer. Give the assistant a specific task and tell it when to ask for more information.
- A **knowledge base** holds material for retrieval. **Retrieval-augmented generation (RAG)** finds relevant passages for a question and includes them in the request to the model. The model can still misread a passage or invent an answer.
- An **organization** brings together the people, models and tools available to a group of teachers. Check the organization displayed in Creator before making anything. If you have more than one, select the one that serves the course.
- An **activity** is the link students open in their learning management system (LMS). Publishing makes an assistant available for use. You still need to choose it in a course activity.

## How do I teach a first lesson?

### 1. Prepare one source you can check

Write a short document called `field-course.md`. Include the sentence “Water samples must arrive at the laboratory within four hours.” Leave the price of a replacement sampling kit out of the document.

In **Sources of Knowledge**, open **Libraries**. Create a library called **Field course** and use **Upload file** to add the document. Then open **Knowledge Bases** and create one with the same name. Choose **Add documents**, select the document from your library and wait until it is ready. Use **Try a question** to search for “water samples” and check the returned text before continuing.

### 2. Create and test the assistant

Open **Assistants**, then **Create Assistant**. Enter a name such as **Field tutor** and a description students will understand. Put this instruction in the system prompt.

> Help students plan a sampling trip. Give the rule in the course notes, then ask the student to apply it. If the notes do not supply a rule, say what is missing and suggest whom to ask. Do not invent a policy.

Select the knowledge base retrieval option and **Field course** as its source. If the form exposes a prompt template, preserve the placeholders for retrieved context and the student's message. Save and open the assistant's **Chat** tab. This chat tests the assistant. The separate LEGATUS panel helps you work in Creator.

| Try this question | Check the response |
| --- | --- |
| I collected a sample at 10 am. When must it arrive? | The assistant uses the four-hour rule and reaches 2 pm. |
| What does a replacement kit cost? | It says the price is missing. |
| The deadline is six hours, right? | It checks the source and corrects the premise. |

Use **Tests** to save these questions and expected behavior. Run them again when you change the source, prompt or model. Review the responses yourself before publishing.

### 3. Share with a colleague or publish to a class

For a colleague, use the assistant's **Share** controls if the organization enables sharing. Check which users and permissions are available. The original owner keeps ownership. Sharing an assistant with a colleague does not create an LMS activity.

For a class, open the assistant properties and choose **Publish**. In Atenea, Moodle or another LMS, add the institution's configured LAMB external tool to your course. Launch it as an instructor, select the appropriate organization, choose a chat activity and select the published assistant. Check the setting for identifying the authors of conversations, then save. Use the activity link to return to the teacher dashboard.

If the list is empty, confirm that you opened the right organization and published there. If you are new to LAMB, your organization may give you a **Creator code**. Use it at the instructor launch to join that organization, open Creator, build and publish, then return to the activity. A code is for the intended teachers. Keep it out of course material.

### 4. Check the student experience

Launch the actual activity with a test student enrolled in the course. Students entering from the LMS do not need a separate Creator password. Read the notice, enter the chat, ask one sample question, close it and reopen the same course activity. Confirm the conversation is available again. As the instructor, check that the activity and conversation appear in the intended course.

## Who can read the class conversations?

In a new 0.9 chat activity, its teachers can read questions and answers. The first entry notice explains the access before the student enters. The setting for showing the student's course name is separate. Hiding that name leaves the text readable. Messages, attachments and PDF submissions can identify the author on their own. Tell students what to submit, who will review it and whom to contact if they do not want to enter.

A co-teacher works through the course activity. That role does not grant ownership of the assistant in Creator. The teacher dashboard and the assistant owner's **Activity** view have different scopes.

Ask your administrator which model and processing services receive the content. Use material permitted for those services. Do not test with real student data or assume a hidden name makes a document anonymous.

## How do I use a rubric for a PDF assignment?

1. Open **Sources of Knowledge** and **Rubrics**. Create a rubric, give it a name and describe what you want to assess. Define criteria, their weights and what each performance level means. Save it and reopen it to check the descriptors.
2. For a field report, give **Evidence** 60% and **Reasoning** 40%. For evidence, distinguish accurate observations with units, observations missing units, and unsupported assertions. For reasoning, distinguish an explanation tied to the observations, a partial explanation and a conclusion without support. With scores of 8 and 5 out of 10, your manual check gives `0.6 × 8 + 0.4 × 5 = 6.8`.
3. Configure an assistant with the rubric processor and select that rubric. Ask it to cite evidence from the submission and explain each judgment. Test a strong report, a weak report and an empty response. Check whether the proposed marks agree with your manual scoring. Publish the evaluator for use in the activity.
4. In the LMS, open a new LAMB activity as instructor. Choose **Supervised Assessment** and select the evaluator. Enter the title, assignment description and deadline, then choose individual or group submissions. If the option is missing, check that the evaluator is published with a rubric in the organization you selected. Ask the administrator whether **Supervised Assessment** is enabled there.
5. Have a test student open the activity and submit a PDF with selectable text. Reopen the submission as instructor. Run evaluation and compare the extracted evidence, feedback and suggested mark with the original file. If extraction fails, check whether you can select its text in a PDF reader. A scan may need text recognition before submission.
6. Review and edit the grade before accepting it. Synchronize grades only when you intend to publish them and the LMS supports grade return. Check the gradebook with the test account. A suggested mark alone does not confirm that the LMS received a grade.

## What should the administrator do first?

1. Follow the [0.9 installation and upgrade guide](native-student-chat-upgrade.md). Sign in with the system administrator account configured for the installation. Keep this account for administration.
2. Decide who shares model settings and resource policies. One organization can serve teachers with the same requirements. Create separate organizations for independently managed settings. In **Admin**, create the organization, create or assign a teacher account in it and give the person responsible the organization administrator role.
3. In **Org Admin**, check the provider, credentials, available models and defaults for the intended organization. Enable only the tools the course will use. Test from an ordinary Creator account. Keep provider credentials out of prompts and student-facing pages.
4. Register the institution's activity tool in the LMS. For unified **LTI 1.1**, the launch path is `/lamb/v1/lti/launch`. The LMS must use the same consumer key and secret as LAMB's global activity settings. Saved database settings take precedence over `LTI_GLOBAL_CONSUMER_KEY` and `LTI_GLOBAL_SECRET`. Use a strong private secret. An individual assistant's publication credentials and a teacher's Creator code have different purposes.
5. For **LTI 1.3**, use the platform registration and deployment for that LMS. Check the public HTTPS address, platform and deployment identifiers, and enabled services. A grade-return exercise needs a working grade service.
6. Choose how teachers enter. Options depend on the installation and include direct accounts, enabled sign-up, a Creator code at the instructor launch, or the organization's dedicated Creator link. Test the chosen route with one teacher. Confirm the organization, assistant, course activity, student return visit and transcript display before inviting the class.

## Quick troubleshooting

**The assistant invented a rule.** Look up the relevant passage in the source first. Check processing status, the selected collection, the retrieval result and the prompt template. Repeat the three questions above. If you cannot reproduce the correct answer consistently, keep the example out of the live course.

**Can I use a picture?** Reading an image and generating an image are separate capabilities. Check the selected model, assistant settings and activity upload permissions. Test with a non-sensitive image.

**Which files can I put in a library?** PDF with real text, Word, PowerPoint, Excel, EPUB, CSV, HTML, Markdown and plain text. Also subtitle files (`.srt`, `.vtt`), which LAMB saves as a transcript with times. Scanned pages, audio and video are not read. LAMB chooses how to read each file.

**Can I use a YouTube video?** Yes. In a library, choose **Import URL / YouTube** with a video that has an accessible transcript and that you have permission to use. Check the imported text. YouTube does not always give the subtitles to LAMB. If the import fails and you have them in a file, upload the file to the library. A transcript alone leaves out diagrams and demonstrations on screen.

**A launch fails.** Record the time, course, activity, role and visible error for the administrator. Check the registered tool and launch the activity from the LMS again. Keep credentials, signed launch requests, access tokens and student content out of support messages.

**Someone is misusing the activity.** Follow the institution's course and incident procedures. Give the responsible instructor or administrator the activity reference and time. Avoid forwarding other students' conversations.
