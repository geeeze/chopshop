class AddFirstJobChecklistDismissalToUsers < ActiveRecord::Migration[7.2]
  def change
    add_column :users, :first_job_checklist_dismissed_at, :datetime
  end
end
