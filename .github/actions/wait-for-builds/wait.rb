# The runs API can initially return an empty list even on the first push.
# Determine expected callers from the checked-out template, not API timing.
require 'json'
require 'open3'
require 'uri'
require 'yaml'

def capture(*args)
  output, status = Open3.capture2(*args)
  abort "Cannot determine required service builds (#{args.first} failed)" unless status.success?
  output
end

def matches?(patterns, value)
  Array(patterns).reduce(false) do |matched, pattern|
    negative = pattern.start_with?('!')
    glob = pattern.delete_prefix('!')
    glob += '/*' if glob.end_with?('/**')
    File.fnmatch?(glob, value, File::FNM_PATHNAME | File::FNM_DOTMATCH) ? !negative : matched
  end
end

branch = ENV.fetch('GITHUB_REF_NAME')
sha = ENV.fetch('GITHUB_SHA')
before = JSON.parse(File.read(ENV.fetch('GITHUB_EVENT_PATH'))).fetch('before')
abort 'Invalid push base' unless before.match?(/\A[0-9a-f]{40}\z/)
initial = before == '0' * 40
files = capture('git', 'diff', '--no-renames', '--name-only', '-z', before, sha, '--').split("\0") unless initial

pending = Dir.glob('.github/workflows/build-and-deploy-*.{yml,yaml}').select do |path|
  config = YAML.safe_load_file(path)
  triggers = config.fetch('on') { config.fetch(true) } # YAML 1.1 parses on as true.
  next Array(triggers).include?('push') unless triggers.is_a?(Hash)
  next false unless triggers.key?('push')
  push = triggers['push'] || {}
  next false if push['branches'] && !matches?(push['branches'], branch)
  next false if matches?(push['branches-ignore'], branch)
  next true if initial || !(push['paths'] || push['paths-ignore'])
  files.any? do |file|
    (!push['paths'] || matches?(push['paths'], file)) && !matches?(push['paths-ignore'], file)
  end
end

query = URI.encode_www_form(branch: branch, event: 'push', head_sha: sha, per_page: 100)
until pending.empty?
  pending.delete_if do |path|
    workflow = File.basename(path)
    endpoint = "repos/#{ENV.fetch('GITHUB_REPOSITORY')}/actions/workflows/#{workflow}/runs?#{query}"
    runs = JSON.parse(capture('gh', 'api', endpoint)).fetch('workflow_runs')
    run = runs.max_by { |item| item.fetch('run_number') }
    next false unless run && run.fetch('status') == 'completed'
    abort "Service workflow #{workflow} did not succeed" unless run.fetch('conclusion') == 'success'
    puts "Service workflow #{workflow} succeeded for this push."
    true
  end
  break if pending.empty?
  puts "Waiting for #{pending.join(', ')}"
  sleep Float(ENV.fetch('POLL_SECONDS', '15'))
end
